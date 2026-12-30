import hashlib
import re
from dataclasses import dataclass, field

from . import engine as E
from .engine import Unsupported, bits, and_, not_, ite, op2, extract, zext, sext, concat
from .mir_simd import ARM_VECTOR, MirSimd, PACKED, VECTOR_BITS, is_vector
from .floats import theory, fcmp_flags
from .opaque import WORLD, libm, pure

FRAME_BASE = (E.TAG_STACK << 56) + 0x40000000
FRAME_STRIDE = 0x100000
DEPTH_STRIDE = 0x4000000
INARG_BASE = (E.TAG_STACK << 56) + 0x20000000
SYMBOL_BASE = (0x41 << 56)
FIELD = re.compile(r"(\w+)=(\S+)")
CONDS = {"Eq": 0, "Ne": 1, "Hs": 2, "Lo": 3, "Mi": 4, "Pl": 5, "Hi": 8, "Ls": 9, "Ge": 10, "Lt": 11, "Gt": 12, "Le": 13}
FLOAT_OPS = ("F", "VF", "PackedF", "PackF", "ExtractF", "IntToF", "VSCvtF", "PackedI32ToF", "PackedI8ToF",
             "PackedLoadI8ToF", "PackedF64ToI32")
SIMD_OPS = ("V", "Packed")
FLOAT_SCALAR = ("FBin", "FBinMem", "FUn", "FMAdd", "FCmp", "FCvt", "IntToF", "FArg", "FRet", "FSelect")
FLOAT_MOVES = ("Mov", "MovImm", "Load", "Store", "CtBarrier")
FLOAT_BINARY = {0: "add", 1: "sub", 2: "mul", 3: "div"}
FLOAT_UNARY = {4: "neg", 5: "sqrt", 6: "floor", 7: "ceil", 8: "trunc", 11: "abs"}
C_ARGS = {"amd64": 6, "amd64_windows": 4, "arm64": 8}
SYSTEM_OPS = ("Aarch64",)


@dataclass
class Inst:
    op: str
    fields: dict
    flags: set
    copies: list = None


@dataclass
class MBlock:
    index: int
    insts: list
    term: str
    tfields: dict
    cold: bool = False


@dataclass
class MFunction:
    name: str
    header: dict
    saved: list
    slots: list
    blocks: dict = field(default_factory=dict)
    order: list = field(default_factory=list)
    calls: bool = False


def parse_reg(text):
    if text in ("zr", "frame", "inarg", "imm", "sp"):
        return text
    if text[0] == "r":
        number = int(text[1:])
        return "sp" if number == 31 else f"r{number}"
    if text[0] == "f":
        return f"f{int(text[1:])}"
    if text[0] == "v":
        return f"v{int(text[1:])}"
    raise Unsupported("malformed_mir", text)


def parse_mir(text):
    functions = {}
    current = None
    block = None
    for line in text.splitlines():
        if line.startswith("fn "):
            parts = line.split()
            name = parts[1]
            header = dict(FIELD.findall(line))
            saved_text = line[line.index("saved=[") + 7:line.rindex("]")] if "saved=[" in line else ""
            saved = [parse_reg(item) for item in saved_text.split(",") if item]
            current = MFunction(name, header, saved, [], calls=" calls" in line)
            functions[name] = current
            block = None
            continue
        stripped = line.strip()
        if line.startswith("  slot "):
            current.slots.append({k: int(v) for k, v in FIELD.findall(line)})
            continue
        if line.startswith("  b") and stripped.endswith((":", ": cold")):
            index = int(stripped[1:stripped.index(":")])
            block = MBlock(index, [], None, {}, stripped.endswith("cold"))
            current.blocks[index] = block
            current.order.append(index)
            continue
        if stripped.startswith("-> "):
            body = stripped[3:]
            term = body.split()[0]
            block.term = term
            block.tfields = dict(FIELD.findall(body))
            continue
        if not stripped:
            continue
        op = stripped.split()[0]
        if op == "ParCopy":
            inside = stripped[stripped.index("[") + 1:stripped.rindex("]")]
            copies = []
            for pair in inside.split(", "):
                if not pair:
                    continue
                dst, src = pair.split("<-")
                copies.append((parse_reg(dst), src if src.lstrip("-").isdigit() else parse_reg(src)))
            block.insts.append(Inst(op, {}, set(), copies))
            continue
        fields = dict(FIELD.findall(stripped))
        flags = {word for word in stripped.split()[1:] if "=" not in word}
        block.insts.append(Inst(op, fields, flags))
    return functions


CALLEE_SAVED = {
    "amd64": [f"r{n}" for n in range(19, 24)] + ["r24", "r29"],
    "amd64_windows": [f"r{n}" for n in range(19, 26)] + ["r29"],
    "arm64": [f"r{n}" for n in range(19, 29)] + ["r29"],
}
FLOAT_CALLEE_SAVED = {
    "amd64": (set(), 0),
    "amd64_windows": ({f"f{n}" for n in range(8, 18)}, 128),
    "arm64": ({f"f{n}" for n in range(8, 16)}, 64),
}
GPRS = [f"r{n}" for n in range(31)] + ["sp"]
FLOATS = [f"f{n}" for n in range(32)]


class MirLifter:
    arch = "mir"
    opaque = None

    def __init__(self, functions, target):
        self.functions = functions
        self.target = target
        self.x86 = target != "arm64"
        self.programs = {}
        self.simd = MirSimd(self)

    def sort(self, name):
        return f"(_ BitVec {VECTOR_BITS})" if is_vector(name) else "(_ BitVec 64)"

    def program(self, name):
        found = self.programs.get(name)
        if found is None:
            function = self.functions.get(name)
            if function is None:
                return None
            blocks = {}
            succs = {}
            for index in function.order:
                block = function.blocks[index]
                part = 0
                current = []
                for position, inst in enumerate(block.insts):
                    current.append(inst)
                    last = position == len(block.insts) - 1
                    if inst.op == "Call" and not last and block.insts[position + 1].op != "Trap":
                        key = (index, part)
                        blocks[key] = MBlock(index, current, "Call", {"to": (index, part + 1)})
                        succs[key] = [(index, part + 1)]
                        part += 1
                        current = []
                key = (index, part)
                blocks[key] = MBlock(index, current, block.term, block.tfields, block.cold)
                succs[key] = [(t, 0) for t in self.successors(block)]
            found = E.Lifted(name, (function.order[0], 0), blocks, succs)
            found.function = function
            self.programs[name] = found
        return found

    def vector_block(self, block):
        return any(inst.op in PACKED for inst in block.insts)

    def successors(self, block):
        term = block.term
        f = block.tfields
        if term == "Jump":
            return [int(f["to"])]
        if term in ("Flags", "Zero", "NonZero"):
            return [int(f["then"]), int(f["else"])]
        return []

    def reg(self, state, name):
        if name == "zr":
            return bits(0, 64)
        if name == "imm":
            return bits(state.extra["imm"], 64)
        if name not in state.regs:
            raise Unsupported("malformed_mir", f"reads {name}")
        return state.regs[name]

    def put(self, machine, state, name, value):
        if name == "zr":
            return
        if value.startswith("(") and len(value) > 40:
            value = machine.ctx.bind(value)
        state.regs[name] = value

    def operand(self, inst, key):
        text = inst.fields.get(key)
        return parse_reg(text) if text is not None else None

    def number(self, inst, key, default=0):
        return int(inst.fields.get(key, default))

    def width(self, inst):
        return int(inst.fields.get("width", 8))

    def cond(self, state, name):
        code = CONDS[name]
        f = state.flags
        base = code >> 1
        kind = {0: "eq", 1: "uge", 4: "ugt", 5: "sge", 6: "sgt"}.get(base)
        if kind is not None:
            direct = E.compared((f["N"], f["Z"], f["C"], f["V"]), kind)
            if direct is not None:
                return not_(direct) if code & 1 else direct
        if base == 0:
            term = f["Z"]
        elif base == 1:
            term = f["C"]
        elif base == 2:
            term = f["N"]
        elif base == 4:
            term = and_(f["C"], not_(f["Z"]))
        elif base == 5:
            term = E.eq_(f["N"], f["V"])
        else:
            term = and_(not_(f["Z"]), E.eq_(f["N"], f["V"]))
        return not_(term) if code & 1 else term

    def compare(self, machine, state, left, right, add=False):
        ctx = machine.ctx
        if add:
            wide = op2("bvadd", zext(left, 64, 65), zext(right, 64, 65), 65)
        else:
            wide = op2("bvadd", op2("bvadd", zext(left, 64, 65), zext(E.bnot(right, 64), 64, 65), 65), bits(1, 65), 65)
        wide = ctx.bind(wide, "(_ BitVec 65)")
        result = ctx.bind(extract(63, 0, wide), "(_ BitVec 64)")
        state.flags["N"] = ctx.bind(E.msb(result, 64), "Bool")
        state.flags["Z"] = ctx.bind(E.is_zero(result, 64), "Bool")
        state.flags["C"] = ctx.bind(E.msb(wide, 65), "Bool")
        b = right if add else E.bnot(right, 64)
        sa, sb, sr = E.msb(left, 64), E.msb(b, 64), E.msb(result, 64)
        state.flags["V"] = ctx.bind(and_(E.eq_(sa, sb), not_(E.eq_(sr, sa))), "Bool")
        if not add:
            f = state.flags
            E.record_compare((f["N"], f["Z"], f["C"], f["V"]), left, right, 64)

    def havoc_flags(self, machine, state):
        for name in ("N", "Z", "C", "V"):
            state.flags[name] = machine.ctx.fresh("Bool", "u")

    def address(self, machine, state, program, inst, base_name, offset):
        ctx = machine.ctx
        depth = machine.depth
        if base_name == "frame":
            slot = self.number(inst, "slot")
            return bits(FRAME_BASE + depth * DEPTH_STRIDE + slot * FRAME_STRIDE + offset, 64)
        if base_name == "inarg":
            base = state.extra.get("inarg", bits(INARG_BASE, 64))
            return ctx.add(base, bits(offset, 64))
        return ctx.add(self.reg(state, base_name), bits(offset, 64))

    def load(self, machine, state, path, at, size):
        value, fault = machine.mem.load(state, at, size)
        machine.trap(path, fault)
        return value

    def store(self, machine, state, path, at, value, size):
        machine.trap(path, machine.mem.store(state, at, value, size))

    def execute(self, machine, program, key, state, path):
        block = program.blocks[key]
        for position, inst in enumerate(block.insts):
            machine.ctx.tick()
            if path.alive == "false":
                return []
            if inst.op == "Call":
                return self.call(machine, program, state, path, inst, block, position)
            self.step(machine, program, state, path, inst)
        return self.terminate(machine, program, block, state, path)

    def terminate(self, machine, program, block, state, path):
        ctx = machine.ctx
        term = block.term
        f = block.tfields
        if term == "Jump":
            return [("goto", path.alive, (int(f["to"]), 0), state)]
        if term == "Return":
            return [("ret", path.alive, state)]
        if term in ("Stop", "TailCall"):
            machine.trap(path, "true")
            return []
        if term == "Flags":
            holds = self.cond(state, f["cond"])
        else:
            zero = E.is_zero(self.reg(state, parse_reg(f["reg"])), 64)
            holds = zero if term == "Zero" else not_(zero)
        return [("goto", ctx.bind(and_(path.alive, holds), "Bool"), (int(f["then"]), 0), state),
                ("goto", ctx.bind(and_(path.alive, not_(holds)), "Bool"), (int(f["else"]), 0), state.copy())]

    def call(self, machine, program, state, path, inst, block, position):
        name = inst.fields.get("sym", "")
        last = position == len(block.insts) - 1
        trapping = not last and block.insts[position + 1].op == "Trap"
        callee = self.program(name)
        if callee is None:
            if "panic" in name and trapping:
                machine.trap(path, "true")
                return []
            return self.external(machine, program, state, path, block, name)
        if block.term == "TailCall":
            return [("tail", path.alive, callee, state)]
        if block.term != "Call":
            raise Unsupported("malformed_mir", f"call to {name} does not end its block")
        stack_words = int(callee.function.header.get("stack_words", "0"))
        if stack_words > int(program.function.header.get("out_words", "0")):
            raise Unsupported("malformed_mir", f"insufficient outgoing argument space for {name}")
        entry = state.copy()
        entry.extra["call"] = (callee.function, dict(state.regs), dict(state.extra))
        entry.extra["inarg"] = state.regs["sp"]
        entry.regs["sp"] = machine.ctx.add(state.regs["sp"], bits(-FRAME_STRIDE, 64))
        return [("call", path.alive, callee, block.tfields["to"], entry, len(machine.returns_to))]

    def after_call(self, machine, state, edge):
        callee, before, extra = edge[4].extra["call"]
        result = state.copy()
        result.extra = extra
        words = int(callee.header.get("ret_words", "1"))
        floats = int(callee.header.get("ret_fp", "0"))
        returned = {f"r{i}" for i in range(words)} | {f"fa{i}" for i in range(floats)}
        self.clobber(machine, result, before, returned)
        return result

    def clobber(self, machine, result, before, returned):
        keep = set(CALLEE_SAVED[self.target]) | {"sp"}
        floats, low = FLOAT_CALLEE_SAVED[self.target]
        for name in list(result.regs):
            if name == WORLD:
                continue
            if name in keep or name[0] == "v":
                result.regs[name] = before[name]
            elif name in floats and name in before:
                high = machine.ctx.fresh(f"(_ BitVec {VECTOR_BITS - low})", "c")
                result.regs[name] = machine.ctx.bind(concat(high, extract(low - 1, 0, before[name])),
                                                     self.sort(name))
            elif name not in returned:
                result.regs[name] = machine.ctx.fresh(self.sort(name), "c")
        self.havoc_flags(machine, result)

    def c_args(self, signature):
        places = []
        ints = floats = 0
        for position, ty in enumerate(signature.params):
            is_float = ty[0] == "float"
            index = position if self.target == "amd64_windows" else (floats if is_float else ints)
            if index >= (8 if is_float and self.target != "amd64_windows" else C_ARGS[self.target]):
                raise Unsupported("unsupported_abi", f"{signature.name} takes stack arguments")
            places.append((f"fa{index}" if is_float else f"r{index}", ty[1]))
            if is_float:
                floats += 1
            else:
                ints += 1
        return places

    def external(self, machine, program, state, path, block, name):
        ctx = machine.ctx
        signature = self.opaque.lookup(name) if self.opaque is not None else None
        found = libm(name)
        if signature is None and found is None:
            raise Unsupported("external_call", name)
        if signature is not None and WORLD not in state.regs:
            raise Unsupported("external_call", f"{name} without a call trace")
        before = dict(state.regs)
        if signature is None:
            kind, width = found
            values = [extract(width - 1, 0, self.reg(state, f"fa{i}"), 64) for i in range(3 if kind == "fma" else 1)]
            outputs = {"fa0": zext(pure(ctx.query, kind, width, values), width, 64)}
        else:
            values = [extract(width - 1, 0, self.reg(state, place), 64) for place, width in self.c_args(signature)]
            result, world = self.opaque.call(signature, state.regs[WORLD], values)
            outputs = {WORLD: world}
            if result is not None:
                width = signature.ret[1]
                if signature.ret[0] == "float":
                    outputs["fa0"] = zext(result, width, 64)
                else:
                    high = ctx.fresh(f"(_ BitVec {64 - width})", "c") if width < 64 else None
                    outputs["r0"] = ctx.bind(concat(high, result)) if high else result
        after = state.copy()
        self.clobber(machine, after, before, set(outputs))
        after.regs.update(outputs)
        if block.term == "Call":
            return [("goto", path.alive, block.tfields["to"], after)]
        return self.terminate(machine, program, block, after, path)

    def step(self, machine, program, state, path, inst):
        ctx = machine.ctx
        op = inst.op
        f = inst.fields
        if op.startswith(SYSTEM_OPS) or op == "Atomic":
            raise Unsupported("sys_intrinsic" if op != "Atomic" else "concurrency_atomic", op)
        if op in ("CallReg",):
            raise Unsupported("indirect_unknown", op)
        if op in PACKED:
            self.simd.step(machine, program, state, path, inst)
            return
        if op in ARM_VECTOR and not self.x86:
            self.simd.arm_vector(machine, state, path, inst)
            return
        if op in FLOAT_SCALAR:
            self.float_step(machine, program, state, path, inst)
            return
        if op.startswith(FLOAT_OPS) and op not in ("FrameAddr",):
            raise Unsupported("float_arith", op)
        if op.startswith(SIMD_OPS) and op != "VZero":
            raise Unsupported("simd", op)
        rd = self.operand(inst, "rd")
        rn = self.operand(inst, "rn")
        rm = self.operand(inst, "rm")
        ra = self.operand(inst, "ra")
        imm = self.number(inst, "imm")
        width = self.width(inst)
        state.extra["imm"] = imm
        disp = self.number(inst, "disp")
        for name in (rd, rn, rm, ra):
            if is_vector(name) and op not in FLOAT_MOVES:
                raise Unsupported("float_arith", f"{op} on {name}")
        if op in ("Mov", "CtBarrier"):
            if is_vector(rd) and is_vector(rn):
                state.regs[rd] = self.simd.vreg(machine, state, rn, VECTOR_BITS)
                return
            if width == 16:
                raise Unsupported("simd", "vector move")
            self.put_word(machine, state, rd, self.word(machine, state, rn))
            return
        if op == "MovImm":
            self.put_word(machine, state, rd, bits(imm, 64))
            return
        if op == "ParCopy":
            moves = []
            for dst, src in inst.copies:
                if src.lstrip("-").isdigit():
                    moves.append((dst, bits(int(src), 64), False))
                elif is_vector(src) and is_vector(dst):
                    moves.append((dst, self.simd.vreg(machine, state, src, VECTOR_BITS), True))
                else:
                    moves.append((dst, self.word(machine, state, src), False))
            for dst, value, whole in moves:
                if whole:
                    state.regs[dst] = value
                else:
                    self.put_word(machine, state, dst, value)
            return
        if op in ("Add", "Sub", "Mul", "And", "Orr", "Eor", "AndNot"):
            a = self.reg(state, rn)
            b = self.reg(state, rm)
            if op == "Add":
                value = ctx.add(a, b)
            elif op == "Sub":
                value = ctx.sub(a, b)
            elif op == "AndNot":
                value = op2("bvand", b, E.bnot(a, 64), 64)
            else:
                value = op2({"Mul": "bvmul", "And": "bvand", "Orr": "bvor", "Eor": "bvxor"}[op], a, b, 64)
            self.put(machine, state, rd, value)
            return
        if op in ("AddImm", "SubImm", "AndImm"):
            a = self.reg(state, rn)
            if op == "AddImm":
                value = ctx.add(a, bits(imm, 64))
            elif op == "SubImm":
                value = ctx.sub(a, bits(imm, 64))
            else:
                value = op2("bvand", a, bits(imm, 64), 64)
            self.put(machine, state, rd, value)
            return
        if op in ("AddShift", "SubShift", "AddLsr"):
            a = self.reg(state, rn)
            b = op2("bvlshr" if op == "AddLsr" else "bvshl", self.reg(state, rm), bits(imm, 64), 64)
            value = ctx.add(a, b) if op != "SubShift" else ctx.sub(a, b)
            if op == "AddShift":
                value = ctx.add(value, bits(disp, 64))
            self.put(machine, state, rd, value)
            return
        if op == "EorShift":
            bw = 32 if width == 4 else 64
            a = extract(bw - 1, 0, self.reg(state, rn), 64)
            b = extract(bw - 1, 0, self.reg(state, rm), 64)
            amount = bits(imm % bw, bw)
            shift_kind = disp & 3
            if shift_kind == 0:
                shifted = op2("bvshl", b, amount, bw)
            elif shift_kind == 1:
                shifted = op2("bvlshr", b, amount, bw)
            elif shift_kind == 2:
                shifted = op2("bvashr", b, amount, bw)
            else:
                shifted = E.rotate_right(b, amount, bw)
            value = op2("bvxor", a, shifted, bw)
            self.put(machine, state, rd, zext(value, bw, 64))
            return
        if op in ("Lsl", "Lsr", "Asr"):
            amount = op2("bvand", self.reg(state, rm), bits(63, 64), 64)
            name = {"Lsl": "bvshl", "Lsr": "bvlshr", "Asr": "bvashr"}[op]
            self.put(machine, state, rd, op2(name, self.reg(state, rn), amount, 64))
            return
        if op in ("LslImm", "LsrImm", "AsrImm"):
            name = {"LslImm": "bvshl", "LsrImm": "bvlshr", "AsrImm": "bvashr"}[op]
            self.put(machine, state, rd, op2(name, self.reg(state, rn), bits(imm, 64), 64))
            return
        if op in ("Ror", "Rol", "RorImm"):
            bw = 32 if width == 4 else 64
            value = extract(bw - 1, 0, self.reg(state, rn), 64)
            if op == "RorImm":
                amount = bits(imm % bw, bw)
            else:
                amount = op2("bvand", extract(bw - 1, 0, self.reg(state, rm), 64), bits(bw - 1, bw), bw)
                if op == "Rol":
                    amount = op2("bvand", E.neg(amount, bw), bits(bw - 1, bw), bw)
            self.put(machine, state, rd, zext(E.rotate_right(value, amount, bw), bw, 64))
            return
        if op in ("Blsi", "Blsr"):
            a = self.reg(state, rn)
            other = E.neg(a, 64) if op == "Blsi" else op2("bvsub", a, bits(1, 64), 64)
            self.put(machine, state, rd, op2("bvand", a, other, 64))
            return
        if op in ("MAdd", "MSub"):
            product = op2("bvmul", self.reg(state, rn), self.reg(state, rm), 64)
            acc = self.reg(state, ra)
            self.put(machine, state, rd, op2("bvadd" if op == "MAdd" else "bvsub", acc, product, 64))
            return
        if op in ("SMulH", "UMulH"):
            ext = sext if op == "SMulH" else zext
            full = op2("bvmul", ext(self.reg(state, rn), 64, 128), ext(self.reg(state, rm), 64, 128), 128)
            self.put(machine, state, rd, extract(127, 64, full))
            return
        if op in ("SDiv", "UDiv"):
            self.divide(machine, state, path, inst, rd, rn, rm, width)
            return
        if op in ("Popcnt", "Ctz", "Clz", "Bswap"):
            bw = 32 if width == 4 else 64
            value = extract(bw - 1, 0, self.reg(state, rn), 64)
            if op == "Popcnt":
                result = E.popcount(value, bw)
            elif op == "Ctz":
                result = E.count_trailing(value, bw)
            elif op == "Clz":
                result = E.count_leading(value, bw)
            else:
                result = E.reverse_bytes(value, bw)
            self.put(machine, state, rd, ctx.bind(zext(result, bw, 64)))
            return
        if op in ("AddCarryVal", "AddCarryOut", "SubBorrowVal", "SubBorrowOut"):
            a = self.reg(state, rn)
            b = self.reg(state, rm)
            carry = "false" if ra is None or ra == "zr" else not_(E.is_zero(self.reg(state, ra), 64))
            if op.startswith("Add"):
                wide = op2("bvadd", op2("bvadd", zext(a, 64, 65), zext(b, 64, 65), 65),
                           zext(E.bool_bv(carry, 1), 1, 65), 65)
                if op == "AddCarryVal":
                    value = extract(63, 0, wide)
                else:
                    value = zext(extract(64, 64, wide), 1, 64)
            else:
                diff = op2("bvsub", op2("bvsub", zext(a, 64, 65), zext(b, 64, 65), 65),
                           zext(E.bool_bv(carry, 1), 1, 65), 65)
                if op == "SubBorrowVal":
                    value = extract(63, 0, diff)
                else:
                    value = zext(extract(64, 64, diff), 1, 64)
            self.put(machine, state, rd, ctx.bind(value))
            self.havoc_flags(machine, state)
            return
        if op == "Neg":
            self.put(machine, state, rd, E.neg(self.reg(state, rn), 64))
            return
        if op == "Mvn":
            self.put(machine, state, rd, E.bnot(self.reg(state, rn), 64))
            return
        if op == "Extend":
            bw = 8 * width
            low = extract(bw - 1, 0, self.reg(state, rn), 64)
            self.put(machine, state, rd, (sext if "signed" in inst.flags else zext)(low, bw, 64))
            return
        if op == "Cmp":
            self.compare(machine, state, self.reg(state, rn), self.reg(state, rm))
            return
        if op == "CmpImm":
            self.compare(machine, state, self.reg(state, rn), bits(imm, 64))
            return
        if op == "CmnImm":
            self.compare(machine, state, self.reg(state, rn), bits(imm, 64), add=True)
            return
        if op == "TstImm":
            result = ctx.bind(op2("bvand", self.reg(state, rn), bits(imm, 64), 64))
            state.flags["N"] = ctx.bind(E.msb(result, 64), "Bool")
            state.flags["Z"] = ctx.bind(E.is_zero(result, 64), "Bool")
            state.flags["C"] = "false"
            state.flags["V"] = "false"
            return
        if op == "CSet":
            self.put(machine, state, rd, ctx.bind(E.bool_bv(self.cond(state, f["cond"]))))
            return
        if op in ("CSel", "CSInc"):
            other = self.reg(state, rm)
            if op == "CSInc":
                other = op2("bvadd", other, bits(1, 64), 64)
            self.put(machine, state, rd, ctx.bind(ite(self.cond(state, f["cond"]), self.reg(state, rn), other)))
            return
        if op in ("Load", "Store"):
            if width == 16:
                raise Unsupported("simd", f"{op} of 16 bytes")
            at = self.address(machine, state, program, inst, rn, imm)
            if op == "Load":
                value = self.load(machine, state, path, at, width)
                if is_vector(rd):
                    self.simd.put(machine, state, rd, value, 8 * width)
                    return
                ext = sext if "signed" in inst.flags else zext
                self.put(machine, state, rd, ext(value, 8 * width, 64))
            else:
                if rd == "imm":
                    value = bits(self.number(inst, "vec"), 8 * width)
                else:
                    value = extract(8 * width - 1, 0, self.word(machine, state, rd), 64)
                self.store(machine, state, path, at, value, width)
            return
        if op in ("LoadIdx", "StoreIdx"):
            index = op2("bvshl", self.reg(state, rm), bits(imm, 64), 64)
            at = ctx.add(ctx.add(self.reg(state, rn), index), bits(disp, 64))
            if op == "LoadIdx":
                value = self.load(machine, state, path, at, width)
                ext = sext if "signed" in inst.flags else zext
                self.put(machine, state, rd, ext(value, 8 * width, 64))
            else:
                value = extract(8 * width - 1, 0, self.reg(state, rd), 64)
                self.store(machine, state, path, at, value, width)
            return
        if op == "CopyToFrame":
            source = self.address(machine, state, program, inst, rn, imm)
            depth = machine.depth
            slot = self.number(inst, "slot")
            target = bits(FRAME_BASE + depth * DEPTH_STRIDE + slot * FRAME_STRIDE + self.number(inst, "disp"), 64)
            value = self.load(machine, state, path, source, 16)
            self.store(machine, state, path, target, value, 16)
            return
        if op == "FrameAddr":
            depth = machine.depth
            slot = self.number(inst, "slot")
            self.put(machine, state, rd, bits(FRAME_BASE + depth * DEPTH_STRIDE + slot * FRAME_STRIDE + imm, 64))
            return
        if op in ("SymAddr", "GotAddr"):
            symbol = f.get("sym", "")
            if not symbol.startswith("Lkz_str"):
                raise Unsupported("symbol_data", f"{op} {symbol}")
            self.put(machine, state, rd, bits(SYMBOL_BASE + (int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16) << 8), 64))
            return
        if op == "Trap":
            machine.trap(path, "true")
            return
        if op == "VZero":
            raise Unsupported("simd", op)
        raise Unsupported("unimplemented_opcode", f"MIR {op}")

    def word(self, machine, state, name):
        if is_vector(name):
            return self.simd.vreg(machine, state, name, 64)
        return self.reg(state, name)

    def put_word(self, machine, state, name, value):
        if is_vector(name):
            self.simd.put(machine, state, name, value, 64)
        else:
            self.put(machine, state, name, value)

    def fval(self, machine, state, name, width):
        if name == "zr":
            return bits(0, width)
        if is_vector(name):
            return self.simd.vreg(machine, state, name, width)
        return extract(width - 1, 0, self.reg(state, name), 64)

    def fput(self, machine, state, name, value, width):
        value = machine.ctx.bind(value, f"(_ BitVec {width})")
        if is_vector(name):
            self.simd.put(machine, state, name, value, width)
        else:
            self.put(machine, state, name, zext(value, width, 64))

    def float_step(self, machine, program, state, path, inst):
        ctx = machine.ctx
        floats = theory(ctx.query)
        op = inst.op
        size = self.width(inst)
        if size not in (4, 8):
            raise Unsupported("float_arith", f"{op} of {size} bytes")
        width = 8 * size
        kind = self.number(inst, "imm")
        rd, rn, rm, ra = (self.operand(inst, key) for key in ("rd", "rn", "rm", "ra"))
        if op == "FBin":
            if kind not in FLOAT_BINARY:
                raise Unsupported("float_arith", f"FBin kind {kind}")
            a = self.fval(machine, state, rn, width)
            b = self.fval(machine, state, rm, width)
            self.fput(machine, state, rd, floats.arithmetic(FLOAT_BINARY[kind], a, b, width), width)
            return
        if op == "FBinMem":
            if rm is None:
                b = bits(self.number(inst, "vec"), width)
            else:
                at = self.address(machine, state, program, inst, rm, self.number(inst, "disp"))
                b = self.load(machine, state, path, at, size)
            if kind == 5:
                self.fput(machine, state, rd, floats.unary("sqrt", b, width), width)
                return
            if kind not in FLOAT_BINARY:
                raise Unsupported("float_arith", f"FBinMem kind {kind}")
            a = self.fval(machine, state, rn, width)
            self.fput(machine, state, rd, floats.arithmetic(FLOAT_BINARY[kind], a, b, width), width)
            return
        if op == "FUn":
            if kind not in FLOAT_UNARY:
                raise Unsupported("float_arith", f"FUn kind {kind}")
            a = self.fval(machine, state, rn, width)
            self.fput(machine, state, rd, floats.unary(FLOAT_UNARY[kind], a, width), width)
            return
        if op == "FMAdd":
            values = [self.fval(machine, state, name, width) for name in (rn, rm, ra)]
            self.fput(machine, state, rd, floats.fma(*values, width), width)
            return
        if op == "FCmp":
            a = self.fval(machine, state, rn, width)
            b = self.fval(machine, state, rm or "zr", width)
            for name, value in fcmp_flags(floats, a, b, width).items():
                state.flags[name] = ctx.bind(value, "Bool")
            return
        if op == "FCvt":
            target = 32 if width == 64 else 64
            self.fput(machine, state, rd, floats.resize(self.fval(machine, state, rn, width), width, target), target)
            return
        if op == "IntToF":
            value = self.reg(state, rn)
            converted = floats.from_signed(value, width) if "signed" in inst.flags else \
                floats.from_unsigned(value, width)
            self.fput(machine, state, rd, converted, width)
            return
        if op == "FArg":
            state.regs[f"fa{kind}"] = ctx.bind(zext(self.fval(machine, state, rn, width), width, 64))
            return
        if op == "FRet":
            source = state.regs.get(f"fa{kind}")
            if source is None:
                raise Unsupported("malformed_mir", f"FRet reads fa{kind} before a call writes it")
            self.fput(machine, state, rd, extract(width - 1, 0, source, 64), width)
            return
        chosen = ite(self.cond(state, inst.fields["cond"]), self.fval(machine, state, rn, width),
                     self.fval(machine, state, rm, width))
        self.fput(machine, state, rd, chosen, width)

    def divide(self, machine, state, path, inst, rd, rn, rm, width):
        ctx = machine.ctx
        a = self.reg(state, rn)
        b = self.reg(state, rm)
        signed_ = inst.op == "SDiv"
        if self.x86:
            if width == 4:
                low_a = extract(31, 0, a)
                low_b = extract(31, 0, b)
                machine.trap(path, ctx.bind(E.is_zero(low_b, 32), "Bool"))
                self.put(machine, state, rd, zext(f"(bvudiv {low_a} {low_b})", 32, 64))
                return
            machine.trap(path, ctx.bind(E.is_zero(b, 64), "Bool"))
            if signed_:
                overflow = and_(op2("=", a, bits(1 << 63, 64), 64), op2("=", b, bits(-1, 64), 64))
                if inst.fields.get("div_no_ovf") == "1":
                    machine.trap(path, ctx.bind(overflow, "Bool"))
                self.put(machine, state, rd, ctx.bind(f"(bvsdiv {a} {b})"))
            else:
                self.put(machine, state, rd, ctx.bind(f"(bvudiv {a} {b})"))
            return
        name = "bvsdiv" if signed_ else "bvudiv"
        self.put(machine, state, rd, ctx.bind(ite(E.is_zero(b, 64), bits(0, 64), f"({name} {a} {b})")))
