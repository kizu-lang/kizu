from dataclasses import dataclass

from . import engine as E
from .engine import Unsupported, bits, and_, or_, not_, ite, op2, extract, zext, sext, concat
from .x86_64_lift import Undecodable
from . import arm64_simd as A
from .floats import theory, fcmp_flags
from .opaque import WORLD, libm, pure

ZR = "zr"
SP = "sp"
TERMINATORS = ("b", "bcond", "cbz", "tbz", "ret", "brk", "bl", "br", "blr", "tail")
FP2 = {0: "mul", 1: "div", 2: "add", 3: "sub"}
FP1 = {1: "abs", 2: "neg", 3: "sqrt", 4: "cvt", 5: "cvt", 9: "ceil", 10: "floor", 11: "trunc"}
FLOAT_OPS = ("fp2", "fp1", "fcmp", "fcsel", "fmadd", "fmovi", "cvtf")
VOLATILE = [f"x{n}" for n in range(19)] + ["x30"]


@dataclass
class Insn:
    addr: int
    word: int
    op: str
    a: tuple = ()
    target: int = None
    cc: int = None

    @property
    def next(self):
        return self.addr + 4


def field(word, hi, lo):
    return (word >> lo) & ((1 << (hi - lo + 1)) - 1)


def sign(value, width):
    return value - (1 << width) if value >> (width - 1) & 1 else value


def gpr(number, sp_ok):
    if number == 31:
        return SP if sp_ok else ZR
    return f"x{number}"


def ones(n):
    return (1 << n) - 1


def ror(value, amount, width):
    amount %= width
    return ((value >> amount) | (value << (width - amount))) & ones(width)


def decode_bitmask(n, imms, immr, width):
    length = (n << 6 | (~imms & 0x3f)).bit_length() - 1
    if length < 1:
        raise Undecodable("bitmask immediate")
    size = 1 << length
    levels = size - 1
    s = imms & levels
    r = immr & levels
    if s == levels:
        raise Undecodable("bitmask immediate")
    welem = ones(s + 1)
    elem = ror(welem, r, size)
    result = 0
    for i in range(width // size):
        result |= elem << (i * size)
    return result


def decode(word, addr):
    op0 = field(word, 28, 25)
    if word == 0xD503201F or word & 0xFFFFF01F == 0xD503201F:
        return Insn(addr, word, "nop")
    if op0 in (0b1000, 0b1001):
        return decode_immediate(word, addr)
    if op0 in (0b1010, 0b1011):
        return decode_branch(word, addr)
    if op0 & 0b0101 == 0b0100:
        return decode_memory(word, addr)
    if op0 & 0b0111 == 0b0101:
        return decode_register(word, addr)
    if op0 & 0b0111 == 0b0111:
        return decode_simd(word, addr)
    raise Undecodable(f"{word:#010x} at {addr:#x}")


def decode_immediate(word, addr):
    sf = field(word, 31, 31)
    width = 64 if sf else 32
    rd = field(word, 4, 0)
    rn = field(word, 9, 5)
    kind = field(word, 28, 23)
    if field(word, 28, 24) == 0b10000:
        imm = sign(field(word, 23, 5) << 2 | field(word, 30, 29), 21)
        if field(word, 31, 31):
            value = ((addr >> 12) + imm) << 12
            return Insn(addr, word, "adrp", (gpr(rd, False), value))
        return Insn(addr, word, "adr", (gpr(rd, False), addr + imm))
    if kind in (0b100010, 0b100011):
        op = field(word, 30, 30)
        setflags = field(word, 29, 29)
        imm = field(word, 21, 10) << (12 if field(word, 22, 22) else 0)
        return Insn(addr, word, "subi" if op else "addi",
                    (gpr(rd, not setflags), gpr(rn, True), imm, setflags, width))
    if kind == 0b100100:
        opc = field(word, 30, 29)
        imm = decode_bitmask(field(word, 22, 22), field(word, 15, 10), field(word, 21, 16), width)
        name = ["and", "orr", "eor", "ands"][opc]
        return Insn(addr, word, "logici", (gpr(rd, opc != 3), gpr(rn, False), imm, name, width))
    if kind == 0b100101:
        opc = field(word, 30, 29)
        if opc == 1:
            raise Undecodable(f"move wide {word:#x}")
        shift = field(word, 22, 21) * 16
        imm = field(word, 20, 5)
        return Insn(addr, word, ["movn", "", "movz", "movk"][opc], (gpr(rd, False), imm, shift, width))
    if kind == 0b100110:
        opc = field(word, 30, 29)
        name = ["sbfm", "bfm", "ubfm"][opc] if opc < 3 else None
        if name is None:
            raise Undecodable(f"bitfield {word:#x}")
        return Insn(addr, word, name, (gpr(rd, False), gpr(rn, False), field(word, 21, 16), field(word, 15, 10), width))
    if kind == 0b100111:
        return Insn(addr, word, "extr", (gpr(rd, False), gpr(rn, False), gpr(field(word, 20, 16), False),
                                         field(word, 15, 10), width))
    raise Undecodable(f"{word:#010x} at {addr:#x}")


def decode_branch(word, addr):
    if field(word, 30, 26) == 0b00101:
        target = addr + sign(field(word, 25, 0), 26) * 4
        return Insn(addr, word, "bl" if field(word, 31, 31) else "b", (), target)
    if field(word, 31, 24) == 0b01010100:
        target = addr + sign(field(word, 23, 5), 19) * 4
        return Insn(addr, word, "bcond", (), target, field(word, 3, 0))
    if field(word, 30, 25) == 0b011010:
        target = addr + sign(field(word, 23, 5), 19) * 4
        width = 64 if field(word, 31, 31) else 32
        return Insn(addr, word, "cbz", (gpr(field(word, 4, 0), False), width, field(word, 24, 24)), target)
    if field(word, 30, 25) == 0b011011:
        target = addr + sign(field(word, 18, 5), 14) * 4
        bit_number = field(word, 31, 31) << 5 | field(word, 23, 19)
        return Insn(addr, word, "tbz", (gpr(field(word, 4, 0), False), bit_number, field(word, 24, 24)), target)
    if field(word, 31, 24) == 0b11010100:
        if field(word, 23, 21) == 0b001:
            return Insn(addr, word, "brk")
        raise Unsupported("sys_intrinsic", f"exception {word:#x}")
    if field(word, 31, 25) == 0b1101011:
        opc = field(word, 24, 21)
        rn = gpr(field(word, 9, 5), False)
        if opc == 0:
            return Insn(addr, word, "br", (rn,))
        if opc == 1:
            return Insn(addr, word, "blr", (rn,))
        if opc == 2:
            return Insn(addr, word, "ret", (rn,))
        raise Undecodable(f"branch register {word:#x}")
    if field(word, 31, 22) == 0b1101010100:
        if field(word, 21, 12) == 0b0000110011:
            raise Unsupported("concurrency_atomic", f"barrier {word:#x}")
        raise Unsupported("sys_intrinsic", f"system {word:#x}")
    raise Undecodable(f"{word:#010x} at {addr:#x}")


def memory_kind(size, v, opc):
    if v:
        bytes_ = 16 if (size == 0 and opc & 2) else 1 << size
        return ("v", bytes_, opc & 1 == 1, False)
    if opc == 0:
        return ("x", 1 << size, False, False)
    if opc == 1:
        return ("x", 1 << size, True, False)
    if size == 3:
        raise Unsupported("sys_intrinsic", "prefetch")
    if opc == 2:
        return ("x", 1 << size, True, "x")
    return ("x", 1 << size, True, "w")


def decode_memory(word, addr):
    rn = gpr(field(word, 9, 5), True)
    rt = field(word, 4, 0)
    v = field(word, 26, 26)
    if field(word, 29, 27) == 0b011 and field(word, 24, 24) == 0:
        opc = field(word, 31, 30)
        target = addr + sign(field(word, 23, 5), 19) * 4
        if v:
            size = [4, 8, 16][opc]
            return Insn(addr, word, "ldst", (("v", size, True, False), f"v{rt}", "lit", target, None))
        if opc == 2:
            return Insn(addr, word, "ldst", (("x", 4, True, "x"), gpr(rt, False), "lit", target, None))
        return Insn(addr, word, "ldst", (("x", 4 << opc, True, False), gpr(rt, False), "lit", target, None))
    if field(word, 29, 27) == 0b101:
        opc = field(word, 31, 30)
        mode = field(word, 24, 23)
        load = field(word, 22, 22) == 1
        if v:
            size = [4, 8, 16][opc]
            kind = ("v", size, load, False)
            regs = (f"v{rt}", f"v{field(word, 14, 10)}")
        else:
            size = 8 if opc == 2 else 4
            kind = ("x", size, load, "x" if opc == 1 else False)
            regs = (gpr(rt, False), gpr(field(word, 14, 10), False))
        offset = sign(field(word, 21, 15), 7) * size
        writeback = {1: "post", 2: None, 3: "pre", 0: None}[mode]
        return Insn(addr, word, "ldstp", (kind, regs, rn, offset, writeback))
    if field(word, 29, 27) != 0b111:
        raise Undecodable(f"{word:#010x} at {addr:#x}")
    size = field(word, 31, 30)
    opc = field(word, 23, 22)
    kind = memory_kind(size, v, opc)
    target = f"v{rt}" if v else gpr(rt, False)
    if field(word, 25, 24) == 0b01:
        offset = field(word, 21, 10) * kind[1]
        return Insn(addr, word, "ldst", (kind, target, rn, offset, None))
    if field(word, 21, 21) == 0:
        imm = sign(field(word, 20, 12), 9)
        mode = field(word, 11, 10)
        if mode == 2:
            raise Unsupported("sys_intrinsic", "unprivileged load")
        return Insn(addr, word, "ldst", (kind, target, rn, imm, {0: None, 1: "post", 3: "pre"}[mode]))
    if field(word, 11, 10) == 0b10:
        option = field(word, 15, 13)
        amount = field(word, 12, 12) * (kind[1].bit_length() - 1)
        rm = gpr(field(word, 20, 16), False)
        return Insn(addr, word, "ldst", (kind, target, rn, ("reg", rm, option, amount), None))
    raise Unsupported("concurrency_atomic", f"{word:#x}")


def decode_register(word, addr):
    sf = field(word, 31, 31)
    width = 64 if sf else 32
    rd = field(word, 4, 0)
    rn = field(word, 9, 5)
    rm = field(word, 20, 16)
    top = field(word, 28, 24)
    if top == 0b01010:
        opc = field(word, 30, 29)
        negate = field(word, 21, 21)
        amount = field(word, 15, 10)
        if width == 32 and amount >= 32:
            raise Undecodable(f"{word:#010x} at {addr:#x}")
        name = [["and", "bic"], ["orr", "orn"], ["eor", "eon"], ["ands", "bics"]][opc][negate]
        return Insn(addr, word, "logic", (gpr(rd, False), gpr(rn, False), gpr(rm, False), field(word, 23, 22),
                                          amount, name, width))
    if top == 0b01011:
        op = field(word, 30, 30)
        setflags = field(word, 29, 29)
        if field(word, 21, 21) == 0:
            return Insn(addr, word, "subr" if op else "addr",
                        (gpr(rd, False), gpr(rn, False), gpr(rm, False), field(word, 23, 22), field(word, 15, 10),
                         setflags, width))
        return Insn(addr, word, "subx" if op else "addx",
                    (gpr(rd, not setflags), gpr(rn, True), gpr(rm, False), field(word, 15, 13), field(word, 12, 10),
                     setflags, width))
    top8 = field(word, 28, 21)
    if top8 == 0b11010000:
        return Insn(addr, word, "sbc" if field(word, 30, 30) else "adc",
                    (gpr(rd, False), gpr(rn, False), gpr(rm, False), field(word, 29, 29), width))
    if top8 == 0b11010010:
        return Insn(addr, word, "ccmp", (gpr(rn, False), rm if field(word, 11, 11) else gpr(rm, False),
                                         field(word, 11, 11), field(word, 15, 12), field(word, 3, 0),
                                         field(word, 30, 30), width))
    if top8 == 0b11010100:
        op = field(word, 30, 30)
        op2_ = field(word, 11, 10)
        name = [["csel", "csinc"], ["csinv", "csneg"]][op][op2_]
        return Insn(addr, word, "csel", (gpr(rd, False), gpr(rn, False), gpr(rm, False), field(word, 15, 12), name,
                                         width))
    if top8 == 0b11010110:
        opcode = field(word, 15, 10)
        if field(word, 30, 30) == 0:
            names = {2: "udiv", 3: "sdiv", 8: "lslv", 9: "lsrv", 10: "asrv", 11: "rorv"}
            if opcode not in names:
                raise Undecodable(f"2-source {opcode} at {addr:#x}")
            return Insn(addr, word, "dp2", (gpr(rd, False), gpr(rn, False), gpr(rm, False), names[opcode], width))
        names = {0: "rbit", 1: "rev16", 2: "rev32" if sf else "rev", 3: "rev", 4: "clz", 5: "cls"}
        if opcode not in names:
            raise Undecodable(f"1-source {opcode} at {addr:#x}")
        return Insn(addr, word, "dp1", (gpr(rd, False), gpr(rn, False), names[opcode], width))
    if field(word, 28, 24) == 0b11011:
        op31 = field(word, 23, 21)
        o0 = field(word, 15, 15)
        ra = gpr(field(word, 14, 10), False)
        names = {(0, 0): "madd", (0, 1): "msub", (1, 0): "smaddl", (1, 1): "smsubl", (2, 0): "smulh",
                 (5, 0): "umaddl", (5, 1): "umsubl", (6, 0): "umulh"}
        name = names.get((op31, o0))
        if name is None:
            raise Undecodable(f"3-source at {addr:#x}")
        return Insn(addr, word, "dp3", (gpr(rd, False), gpr(rn, False), gpr(rm, False), ra, name, width))
    raise Undecodable(f"{word:#010x} at {addr:#x}")


def decode_simd(word, addr):
    rd = field(word, 4, 0)
    rn = field(word, 9, 5)
    if word & 0x7F3FFC00 == 0x1E260000 or word & 0x7F3FFC00 == 0x1E270000:
        ftype = field(word, 23, 22)
        sf = field(word, 31, 31)
        to_float = field(word, 16, 16) == 1
        if (sf, ftype) not in ((1, 1), (0, 0)):
            raise Unsupported("float_arith", f"fmov {word:#x}")
        width = 64 if sf else 32
        if to_float:
            return Insn(addr, word, "fmov_in", (f"v{rd}", gpr(rn, False), width))
        return Insn(addr, word, "fmov_out", (gpr(rd, False), f"v{rn}", width))
    if word & 0xFF3FFC00 == 0x1E204000:
        width = 64 if field(word, 22, 22) else 32
        return Insn(addr, word, "fmov_v", (f"v{rd}", f"v{rn}", width))
    if word & 0xFFE0FC00 == 0x4EA01C00 and field(word, 20, 16) == rn:
        return Insn(addr, word, "vmov", (f"v{rd}", f"v{rn}"))
    if word & 0xFFFFFC00 == 0x0E205800:
        return Insn(addr, word, "cnt8b", (f"v{rd}", f"v{rn}"))
    if word & 0xFFFFFC00 == 0x0E31B800:
        return Insn(addr, word, "addv8b", (f"v{rd}", f"v{rn}"))
    if word & 0xFFFFFFE0 == 0x6F00E400:
        return Insn(addr, word, "vzero", (f"v{rd}",))
    found = decode_float(word, addr)
    if found is not None:
        return found
    if field(word, 28, 24) == 0b11110:
        raise Unsupported("float_arith", f"{word:#010x}")
    found = A.decode(word, addr, lambda kind, args: Insn(addr, word, "neon_" + kind, args))
    if found is None:
        raise Unsupported("simd", f"{word:#010x}")
    return found


def float_width(word):
    ftype = field(word, 23, 22)
    if ftype > 1 or field(word, 31, 29) not in (0, 4, 1, 5):
        return None
    return 64 if ftype else 32


def expand_immediate(imm8, width):
    exponent, fraction = (11, 52) if width == 64 else (8, 23)
    high = (imm8 >> 6) & 1
    sign_bit = imm8 >> 7
    exp = ((high ^ 1) << (exponent - 1)) | ((((1 << (exponent - 3)) - 1) if high else 0) << 2) | ((imm8 >> 4) & 3)
    return (sign_bit << (width - 1)) | (exp << fraction) | ((imm8 & 15) << (fraction - 4))


def decode_float(word, addr):
    width = float_width(word)
    if width is None:
        return None
    rd = f"v{field(word, 4, 0)}"
    rn = f"v{field(word, 9, 5)}"
    rm = f"v{field(word, 20, 16)}"
    if field(word, 31, 24) == 0x1F:
        if field(word, 21, 21) or field(word, 15, 15):
            raise Unsupported("float_arith", f"fused multiply variant {word:#010x}")
        return Insn(addr, word, "fmadd", (rd, rn, rm, f"v{field(word, 14, 10)}", width))
    if field(word, 31, 24) != 0x1E or not field(word, 21, 21):
        if word & 0x7F3FFC00 in (0x1E220000, 0x1E230000):
            source = 64 if field(word, 31, 31) else 32
            return Insn(addr, word, "cvtf", (rd, gpr(field(word, 9, 5), False), word & 0x10000 == 0, source,
                                             width))
        return None
    if word & 0xFF200C00 == 0x1E200800:
        kind = FP2.get(field(word, 15, 12))
        if kind is None:
            raise Unsupported("float_arith", f"fp 2-source {word:#010x}")
        return Insn(addr, word, "fp2", (rd, rn, rm, kind, width))
    if word & 0xFF207C00 == 0x1E204000 and field(word, 20, 15):
        kind = FP1.get(field(word, 20, 15))
        if kind is None:
            raise Unsupported("float_arith", f"fp 1-source {word:#010x}")
        if kind == "cvt":
            target = 32 if field(word, 15, 15) == 0 else 64
            return Insn(addr, word, "fp1", (rd, rn, kind, width, target))
        return Insn(addr, word, "fp1", (rd, rn, kind, width, width))
    if word & 0xFF20FC07 == 0x1E202000:
        return Insn(addr, word, "fcmp", (rn, None if field(word, 3, 3) else rm, width))
    if word & 0xFF200C00 == 0x1E200C00:
        return Insn(addr, word, "fcsel", (rd, rn, rm, field(word, 15, 12), width))
    if word & 0xFF201FE0 == 0x1E201000:
        return Insn(addr, word, "fmovi", (rd, expand_immediate(field(word, 20, 13), width), width))
    return None


@dataclass
class Block:
    start: int
    insns: list
    succs: list
    table: list = None


class Arm64Lifter:
    arch = "arm64"
    sret_register = "x8"

    def gp_argument(self, index):
        if index >= 8:
            raise Unsupported("unsupported_abi", "more than eight GP arguments")
        return f"x{index}"

    def stack_arguments(self, top):
        return top

    def return_registers(self, c_return):
        return ("x0", "x1", "x2", "x3")
    opaque = None

    def __init__(self, obj, darwin):
        self.obj = obj
        self.darwin = darwin
        self.neon = A.Arm64Simd(self)
        self.counted = {}
        self.programs = {}
        self.islands = {}

    def sort(self, name):
        return "(_ BitVec 128)" if name.startswith("v") else "(_ BitVec 64)"

    def fetch(self, addr):
        raw = self.obj.code_bytes(addr, 4)
        if raw is None:
            raise Undecodable(f"no code at {addr:#x}")
        return decode(int.from_bytes(raw, "little"), addr)

    def program(self, function):
        found = self.programs.get(function.name)
        if found is None:
            found = self.build(function)
            self.programs[function.name] = found
        return found

    def build(self, function):
        start = function.address(self.obj)
        end = self.obj.sections[function.section].base + function.end
        insns = {}
        leaders = {start}
        tables = {}
        work = [(start, {}, None)]
        seen = set()
        while work:
            addr, consts, last_cmp = work.pop()
            consts = dict(consts)
            consts["history"] = list(consts.get("history", []))
            while True:
                if addr in seen:
                    break
                if not start <= addr < end:
                    raise Undecodable(f"control leaves {function.name} at {addr:#x}")
                seen.add(addr)
                insn = self.fetch(addr)
                insns[addr] = insn
                last_cmp = self.track(insn, consts, last_cmp)
                if insn.op == "b" and not start <= insn.target < end:
                    insn.op = "tail"
                    break
                if insn.op in ("b", "bcond", "cbz", "tbz"):
                    leaders.add(insn.target)
                    work.append((insn.target, consts, last_cmp))
                    if insn.op == "b":
                        break
                    leaders.add(insn.next)
                elif insn.op in ("bl", "blr"):
                    leaders.add(insn.next)
                elif insn.op == "br":
                    targets = self.jump_table(insn, consts, last_cmp)
                    tables[addr] = targets
                    for target in targets:
                        leaders.add(target)
                        work.append((target, {}, None))
                    break
                elif insn.op in ("ret", "brk"):
                    break
                addr = insn.next
        blocks = {}
        succs = {}
        for leader in sorted(leaders):
            if leader not in insns:
                raise Undecodable(f"branch to undecoded {leader:#x}")
            body = []
            addr = leader
            while True:
                insn = insns[addr]
                body.append(insn)
                if insn.op in TERMINATORS:
                    break
                if insn.next in leaders or insn.next not in insns:
                    break
                addr = insn.next
            last = body[-1]
            if last.op in ("bcond", "cbz", "tbz"):
                nexts = [last.target, last.next]
            elif last.op == "b":
                nexts = [last.target]
            elif last.op in ("bl", "blr"):
                nexts = [last.next]
            elif last.op == "br":
                nexts = list(tables[last.addr])
            elif last.op in ("ret", "brk", "tail"):
                nexts = []
            else:
                nexts = [last.next]
            blocks[leader] = Block(leader, body, nexts, tables.get(last.addr))
            succs[leader] = [n for n in nexts if n in insns]
        return E.Lifted(function.name, start, blocks, succs)

    def track(self, insn, consts, last_cmp):
        if insn.op in ("adrp", "adr"):
            consts[insn.a[0]] = insn.a[1]
            consts.setdefault("history", []).append(insn.a[1])
        elif insn.op == "addi" and insn.a[1] in consts and not insn.a[3]:
            consts[insn.a[0]] = consts[insn.a[1]] + insn.a[2]
            consts.setdefault("history", []).append(consts[insn.a[0]])
        elif insn.op == "subi" and insn.a[0] == ZR and insn.a[3]:
            return insn.a[2]
        return last_cmp

    def jump_table(self, insn, consts, last_cmp):
        if last_cmp is None:
            raise Unsupported("indirect_unknown", f"br at {insn.addr:#x}")
        history = consts.get("history", [])
        anchor = None
        table = None
        for value in reversed(history):
            section = self.obj.section_of(value)
            code = section is not None and self.obj.sections[section].code and value <= insn.addr
            if code and anchor is None:
                anchor = value
            elif not code and table is None and section is not None:
                table = value
        if anchor is None or table is None:
            raise Unsupported("indirect_unknown", f"br at {insn.addr:#x}")
        count = last_cmp + 1
        raw = self.obj.read(table, 4 * count)
        if raw is None:
            raise Unsupported("indirect_unknown", f"table at {table:#x}")
        targets = []
        for index in range(count):
            offset = int.from_bytes(raw[4 * index:4 * index + 4], "little", signed=True)
            targets.append(anchor + offset)
            self.islands[table + 4 * index] = raw[4 * index:4 * index + 4]
        return targets

    def get(self, state, name, width=64):
        if name == ZR:
            return bits(0, width)
        value = state.regs[name]
        return value if width == 64 else extract(width - 1, 0, value)

    def put(self, machine, state, name, value, width=64):
        if name == ZR:
            return
        if width == 32:
            value = zext(value, 32, 64)
        if value.startswith("(") and len(value) > 40:
            value = machine.ctx.bind(value)
        state.regs[name] = value

    def nzcv_logic(self, machine, state, result, width):
        ctx = machine.ctx
        result = ctx.bind(result, f"(_ BitVec {width})")
        state.flags["N"] = ctx.bind(E.msb(result, width), "Bool")
        state.flags["Z"] = ctx.bind(E.is_zero(result, width), "Bool")
        state.flags["C"] = "false"
        state.flags["V"] = "false"
        return result

    def add_with_carry(self, machine, state, a, b, carry, width, setflags, subtrahend=None):
        ctx = machine.ctx
        if subtrahend is not None:
            owed = zext(E.bool_bv(not_(carry), 1), 1, width + 1)
            low = op2("bvadd", zext(subtrahend, width, width + 1), owed, width + 1)
            wide = op2("bvsub", zext(a, width, width + 1), low, width + 1)
        else:
            wide = op2("bvadd", op2("bvadd", zext(a, width, width + 1), zext(b, width, width + 1), width + 1),
                       zext(E.bool_bv(carry, 1), 1, width + 1), width + 1)
        if E.num(wide) is None and setflags:
            wide = ctx.bind(wide, f"(_ BitVec {width + 1})")
        result = extract(width - 1, 0, wide)
        if setflags:
            result = ctx.bind(result, f"(_ BitVec {width})")
            state.flags["N"] = ctx.bind(E.msb(result, width), "Bool")
            state.flags["Z"] = ctx.bind(E.is_zero(result, width), "Bool")
            if subtrahend is not None:
                state.flags["C"] = ctx.bind(not_(f"(bvult {zext(a, width, width + 1)} {low})"), "Bool")
            else:
                state.flags["C"] = ctx.bind(E.msb(wide, width + 1), "Bool")
            sa, sb, sr = E.msb(a, width), E.msb(b, width), E.msb(result, width)
            state.flags["V"] = ctx.bind(and_(E.eq_(sa, sb), not_(E.eq_(sr, sa))), "Bool")
            if subtrahend is not None and carry == "true":
                f = state.flags
                E.record_compare((f["N"], f["Z"], f["C"], f["V"]), a, subtrahend, width)
        return result

    def cond(self, state, cc):
        f = state.flags
        base = cc >> 1
        kind = {0: "eq", 1: "uge", 4: "ugt", 5: "sge", 6: "sgt"}.get(base)
        if kind is not None and cc != 15:
            direct = E.compared((f["N"], f["Z"], f["C"], f["V"]), kind)
            if direct is not None:
                return not_(direct) if cc & 1 else direct
        if base == 0:
            term = f["Z"]
        elif base == 1:
            term = f["C"]
        elif base == 2:
            term = f["N"]
        elif base == 3:
            term = f["V"]
        elif base == 4:
            term = and_(f["C"], not_(f["Z"]))
        elif base == 5:
            term = E.eq_(f["N"], f["V"])
        elif base == 6:
            term = and_(not_(f["Z"]), E.eq_(f["N"], f["V"]))
        else:
            return "true"
        return not_(term) if cc & 1 and cc != 15 else term

    def shifted(self, value, kind, amount, width):
        if amount == 0:
            return value
        name = ["bvshl", "bvlshr", "bvashr", None][kind]
        if name is None:
            return E.rotate_right(value, bits(amount, width), width)
        return op2(name, value, bits(amount, width), width)

    def extended(self, value, option, amount, width):
        size = [8, 16, 32, 64][option & 3]
        low = extract(size - 1, 0, value, 64)
        grown = (sext if option & 4 else zext)(low, size, width) if size < width else extract(width - 1, 0, value, 64)
        return op2("bvshl", grown, bits(amount, width), width) if amount else grown

    def execute(self, machine, program, key, state, path):
        block = program.blocks[key]
        for insn in block.insns:
            machine.ctx.tick()
            if path.alive == "false":
                return []
            result = self.step(machine, program, block, state, path, insn)
            if result is not None:
                return result
        return [("goto", path.alive, block.succs[0], state)] if block.succs else []

    def step(self, machine, program, block, state, path, insn):
        ctx = machine.ctx
        op = insn.op
        a = insn.a
        if op == "nop":
            return None
        if op in ("adr", "adrp"):
            self.put(machine, state, a[0], bits(a[1], 64))
            return None
        if op in ("addi", "subi"):
            rd, rn, imm, setflags, width = a
            left = self.get(state, rn, width)
            if op == "addi":
                if not setflags and width == 64:
                    self.put(machine, state, rd, ctx.add(left, bits(imm, 64)))
                    return None
                result = self.add_with_carry(machine, state, left, bits(imm, width), "false", width, setflags)
            else:
                if not setflags and width == 64:
                    self.put(machine, state, rd, ctx.sub(left, bits(imm, 64)))
                    return None
                result = self.add_with_carry(machine, state, left, E.bnot(bits(imm, width), width), "true", width,
                                             setflags, bits(imm, width))
            self.put(machine, state, rd, result, width)
            return None
        if op == "logici":
            rd, rn, imm, name, width = a
            left = self.get(state, rn, width)
            kind = {"and": "bvand", "ands": "bvand", "orr": "bvor", "eor": "bvxor"}[name]
            result = op2(kind, left, bits(imm, width), width)
            if name == "ands":
                result = self.nzcv_logic(machine, state, result, width)
            self.put(machine, state, rd, result, width)
            return None
        if op in ("movz", "movn", "movk"):
            rd, imm, shift, width = a
            if op == "movz":
                value = bits(imm << shift, width)
            elif op == "movn":
                value = bits(~(imm << shift), width)
            else:
                old = self.get(state, rd, width)
                keep = E.bnot(bits(0xFFFF << shift, width), width)
                value = op2("bvor", op2("bvand", old, keep, width), bits(imm << shift, width), width)
            self.put(machine, state, rd, value, width)
            return None
        if op in ("sbfm", "ubfm", "bfm"):
            self.bitfield(machine, state, insn)
            return None
        if op == "extr":
            rd, rn, rm, lsb, width = a
            joined = concat(self.get(state, rn, width), self.get(state, rm, width))
            self.put(machine, state, rd, extract(lsb + width - 1, lsb, joined), width)
            return None
        if op == "logic":
            rd, rn, rm, shift, amount, name, width = a
            right = self.shifted(self.get(state, rm, width), shift, amount, width)
            left = self.get(state, rn, width)
            if name in ("bic", "orn", "eon", "bics"):
                right = E.bnot(right, width)
            kind = {"and": "bvand", "bic": "bvand", "ands": "bvand", "bics": "bvand", "orr": "bvor", "orn": "bvor",
                    "eor": "bvxor", "eon": "bvxor"}[name]
            result = op2(kind, left, right, width)
            if name in ("ands", "bics"):
                result = self.nzcv_logic(machine, state, result, width)
            self.put(machine, state, rd, result, width)
            return None
        if op in ("addr", "subr", "addx", "subx"):
            if op in ("addr", "subr"):
                rd, rn, rm, shift, amount, setflags, width = a
                right = self.shifted(self.get(state, rm, width), shift, amount, width)
            else:
                rd, rn, rm, option, amount, setflags, width = a
                right = self.extended(self.get(state, rm, 64), option, amount, width)
            left = self.get(state, rn, width)
            if not setflags and width == 64:
                self.put(machine, state, rd, ctx.add(left, right) if op[0] == "a" else ctx.sub(left, right))
                return None
            if op[0] == "a":
                result = self.add_with_carry(machine, state, left, right, "false", width, setflags)
            else:
                result = self.add_with_carry(machine, state, left, E.bnot(right, width), "true", width, setflags,
                                             right)
            self.put(machine, state, rd, result, width)
            return None
        if op in ("adc", "sbc"):
            rd, rn, rm, setflags, width = a
            right = self.get(state, rm, width)
            subtrahend = None
            if op == "sbc":
                subtrahend = right
                right = E.bnot(right, width)
            result = self.add_with_carry(machine, state, self.get(state, rn, width), right, state.flags["C"], width,
                                         setflags, subtrahend)
            self.put(machine, state, rd, result, width)
            return None
        if op == "ccmp":
            rn, rm, immediate, cc, nzcv, subtract, width = a
            right = bits(rm, width) if immediate else self.get(state, rm, width)
            holds = ctx.bind(self.cond(state, cc), "Bool")
            trial = dict(state.flags)
            scratch = E.State({}, trial, {})
            left = self.get(state, rn, width)
            if subtract:
                self.add_with_carry(machine, scratch, left, E.bnot(right, width), "true", width, True)
            else:
                self.add_with_carry(machine, scratch, left, right, "false", width, True)
            for name, position in (("N", 3), ("Z", 2), ("C", 1), ("V", 0)):
                fixed = "true" if nzcv >> position & 1 else "false"
                state.flags[name] = ctx.bind(ite(holds, scratch.flags[name], fixed), "Bool")
            return None
        if op == "csel":
            rd, rn, rm, cc, name, width = a
            other = self.get(state, rm, width)
            if name == "csinc":
                other = op2("bvadd", other, bits(1, width), width)
            elif name == "csinv":
                other = E.bnot(other, width)
            elif name == "csneg":
                other = E.neg(other, width)
            value = ite(self.cond(state, cc), self.get(state, rn, width), other)
            self.put(machine, state, rd, ctx.bind(value, f"(_ BitVec {width})"), width)
            return None
        if op == "dp2":
            rd, rn, rm, name, width = a
            left = self.get(state, rn, width)
            right = self.get(state, rm, width)
            if name == "udiv":
                value = ite(E.is_zero(right, width), bits(0, width), f"(bvudiv {left} {right})")
            elif name == "sdiv":
                value = ite(E.is_zero(right, width), bits(0, width), f"(bvsdiv {left} {right})")
            elif name == "rorv":
                value = E.rotate_right(left, op2("bvand", right, bits(width - 1, width), width), width)
            else:
                kind = {"lslv": "bvshl", "lsrv": "bvlshr", "asrv": "bvashr"}[name]
                value = op2(kind, left, op2("bvand", right, bits(width - 1, width), width), width)
            self.put(machine, state, rd, ctx.bind(value, f"(_ BitVec {width})"), width)
            return None
        if op == "dp1":
            rd, rn, name, width = a
            value = self.get(state, rn, width)
            if name == "rbit":
                result = E.reverse_bits(value, width)
            elif name == "rev":
                result = E.reverse_bytes(value, width)
            elif name == "rev16":
                result = concat(*[E.reverse_bytes(extract(16 * i + 15, 16 * i, value), 16)
                                  for i in reversed(range(width // 16))])
            elif name == "rev32":
                result = concat(*[E.reverse_bytes(extract(32 * i + 31, 32 * i, value), 32)
                                  for i in reversed(range(width // 32))])
            elif name == "clz":
                result = E.count_leading(value, width)
            else:
                raise Undecodable("cls")
            self.put(machine, state, rd, ctx.bind(result, f"(_ BitVec {width})"), width)
            return None
        if op == "dp3":
            rd, rn, rm, ra, name, width = a
            if name in ("madd", "msub"):
                product = op2("bvmul", self.get(state, rn, width), self.get(state, rm, width), width)
                acc = self.get(state, ra, width)
                value = op2("bvadd" if name == "madd" else "bvsub", acc, product, width)
            elif name in ("smulh", "umulh"):
                ext = sext if name == "smulh" else zext
                full = op2("bvmul", ext(self.get(state, rn), 64, 128), ext(self.get(state, rm), 64, 128), 128)
                value = extract(127, 64, full)
            else:
                ext = sext if name[0] == "s" else zext
                product = op2("bvmul", ext(self.get(state, rn, 32), 32, 64), ext(self.get(state, rm, 32), 32, 64), 64)
                value = op2("bvadd" if "add" in name else "bvsub", self.get(state, ra), product, 64)
                width = 64
            self.put(machine, state, rd, ctx.bind(value, f"(_ BitVec {width})"), width)
            return None
        if op == "ldst":
            self.single(machine, state, path, insn)
            return None
        if op == "ldstp":
            self.pair(machine, state, path, insn)
            return None
        if op in ("fmov_in", "fmov_out", "fmov_v", "vmov", "cnt8b", "addv8b", "vzero"):
            self.vector(machine, state, insn)
            return None
        if op.startswith("neon_"):
            self.neon.step(machine, state, insn)
            return None
        if op in FLOAT_OPS:
            self.float_step(machine, state, insn)
            return None
        if op == "b":
            return [("goto", path.alive, insn.target, state)]
        if op == "bcond":
            holds = self.cond(state, insn.cc)
            return [("goto", ctx.bind(and_(path.alive, holds), "Bool"), insn.target, state),
                    ("goto", ctx.bind(and_(path.alive, not_(holds)), "Bool"), insn.next, state.copy())]
        if op == "cbz":
            reg_name, width, nonzero = a
            zero = E.is_zero(self.get(state, reg_name, width), width)
            holds = not_(zero) if nonzero else zero
            return [("goto", ctx.bind(and_(path.alive, holds), "Bool"), insn.target, state),
                    ("goto", ctx.bind(and_(path.alive, not_(holds)), "Bool"), insn.next, state.copy())]
        if op == "tbz":
            reg_name, number, nonzero = a
            set_ = E.bit(self.get(state, reg_name), number)
            holds = set_ if nonzero else not_(set_)
            return [("goto", ctx.bind(and_(path.alive, holds), "Bool"), insn.target, state),
                    ("goto", ctx.bind(and_(path.alive, not_(holds)), "Bool"), insn.next, state.copy())]
        if op == "brk":
            machine.trap(path, "true")
            return []
        if op == "ret":
            expected = machine.returns_to[-1]
            machine.violate(path, not_(op2("=", self.get(state, a[0]), bits(expected, 64), 64)))
            return [("ret", path.alive, state)]
        if op == "bl":
            return self.call(machine, state, path, insn)
        if op == "tail":
            function = self.obj.by_address.get(insn.target)
            if function is None:
                name = self.obj.extern_name(insn.target) or f"{insn.target:#x}"
                if "panic" in name:
                    machine.trap(path, "true")
                    return []
                raise Unsupported("external_call", name)
            return [("tail", path.alive, self.program(function), state)]
        if op == "blr":
            raise Unsupported("indirect_unknown", "blr")
        if op == "br":
            target = self.get(state, a[0])
            edges = []
            hits = []
            for candidate in block.table:
                hit = op2("=", target, bits(candidate, 64), 64)
                hits.append(hit)
                edges.append(("goto", ctx.bind(and_(path.alive, hit), "Bool"), candidate, state.copy()))
            machine.violate(path, not_(or_(*hits)))
            edges.append(("stuck", ctx.bind(and_(path.alive, not_(or_(*hits))), "Bool")))
            return edges
        raise Undecodable(op)

    def bitfield(self, machine, state, insn):
        rd, rn, immr, imms, width = insn.a
        source = self.get(state, rn, width)
        if insn.op == "bfm":
            dest = self.get(state, rd, width)
        else:
            dest = bits(0, width)
        if imms >= immr:
            length = imms - immr + 1
            field_value = extract(imms, immr, source)
            position = 0
        else:
            length = imms + 1
            field_value = extract(imms, 0, source)
            position = width - immr
        if insn.op == "sbfm":
            top = position + length
            placed = field_value if not position else concat(field_value, bits(0, position))
            result = sext(placed, top, width) if top < width else placed
        elif insn.op == "ubfm":
            placed = field_value if not position else concat(field_value, bits(0, position))
            result = zext(placed, position + length, width)
        else:
            parts = []
            if position + length < width:
                parts.append(extract(width - 1, position + length, dest))
            parts.append(field_value)
            if position:
                parts.append(extract(position - 1, 0, dest))
            result = concat(*parts)
        self.put(machine, state, rd, machine.ctx.bind(result, f"(_ BitVec {width})"), width)

    def base_address(self, machine, state, path, rn):
        base = self.get(state, rn)
        if rn == SP:
            value = E.num(base)
            if value is not None and value % 16:
                machine.violate(path, "true")
        return base

    def access(self, machine, state, path, at, size, writing):
        value = E.num(at)
        if value is not None and E.tag_of(value) == E.TAG_STACK:
            sp = E.num(state.regs[SP])
            frame = self.frame
            low_ok = sp is None or value >= sp - frame.redzone
            if not (low_ok and value + size <= frame.top):
                machine.violate(path, "true")
        if writing:
            return None
        loaded, fault = machine.mem.load(state, at, size)
        machine.trap(path, fault)
        return loaded

    def write_memory(self, machine, state, path, at, value, size):
        self.access(machine, state, path, at, size, True)
        machine.trap(path, machine.mem.store(state, at, value, size))

    def single(self, machine, state, path, insn):
        ctx = machine.ctx
        kind, target, rn, offset, writeback = insn.a
        bank, size, load, signed_to = kind
        if rn == "lit":
            at = bits(offset, 64)
            base = None
        else:
            base = self.base_address(machine, state, path, rn)
            if isinstance(offset, tuple):
                _, rm, option, amount = offset
                at = ctx.add(base, self.extended(self.get(state, rm), option, amount, 64))
            elif writeback == "post":
                at = base
            else:
                at = ctx.add(base, bits(offset, 64))
        if writeback == "pre":
            self.put(machine, state, rn, at)
        if load:
            value = self.access(machine, state, path, at, size, False)
            if bank == "v":
                state.regs[target] = ctx.bind(zext(value, 8 * size, 128), "(_ BitVec 128)")
            elif signed_to == "x":
                self.put(machine, state, target, sext(value, 8 * size, 64))
            elif signed_to == "w":
                self.put(machine, state, target, sext(value, 8 * size, 32), 32)
            else:
                self.put(machine, state, target, zext(value, 8 * size, 64))
        else:
            if bank == "v":
                value = extract(8 * size - 1, 0, state.regs[target], 128)
            else:
                value = extract(8 * size - 1, 0, self.get(state, target), 64)
            self.write_memory(machine, state, path, at, value, size)
        if writeback == "post":
            self.put(machine, state, rn, ctx.add(base, bits(offset, 64)))

    def pair(self, machine, state, path, insn):
        ctx = machine.ctx
        kind, regs, rn, offset, writeback = insn.a
        bank, size, load, signed_to = kind
        if bank != "v" and ((load and regs[0] == regs[1] != ZR) or (writeback and rn in regs and rn != SP)):
            machine.violate(path, "true")
        base = self.base_address(machine, state, path, rn)
        at = base if writeback == "post" else ctx.add(base, bits(offset, 64))
        if writeback == "pre":
            self.put(machine, state, rn, at)
        values = []
        for index, name in enumerate(regs):
            place = ctx.add(at, bits(index * size, 64))
            if load:
                values.append(self.access(machine, state, path, place, size, False))
            else:
                value = extract(8 * size - 1, 0, state.regs[name] if bank == "v" else self.get(state, name),
                                128 if bank == "v" else 64)
                self.write_memory(machine, state, path, place, value, size)
        if load:
            for name, value in zip(regs, values):
                if bank == "v":
                    state.regs[name] = ctx.bind(zext(value, 8 * size, 128), "(_ BitVec 128)")
                elif signed_to == "x":
                    self.put(machine, state, name, sext(value, 32, 64))
                else:
                    self.put(machine, state, name, zext(value, 8 * size, 64))
        if writeback == "post":
            self.put(machine, state, rn, ctx.add(base, bits(offset, 64)))

    def vector(self, machine, state, insn):
        ctx = machine.ctx
        op = insn.op
        a = insn.a
        if op == "fmov_in":
            state.regs[a[0]] = zext(self.get(state, a[1], a[2]), a[2], 128)
        elif op == "fmov_out":
            self.put(machine, state, a[0], extract(a[2] - 1, 0, state.regs[a[1]]), a[2])
        elif op == "fmov_v":
            state.regs[a[0]] = zext(extract(a[2] - 1, 0, state.regs[a[1]]), a[2], 128)
        elif op == "vmov":
            state.regs[a[0]] = state.regs[a[1]]
        elif op == "vzero":
            state.regs[a[0]] = bits(0, 128)
        elif op == "cnt8b":
            source = state.regs[a[1]]
            lanes = [E.popcount(extract(8 * i + 7, 8 * i, source), 8) for i in reversed(range(8))]
            result = ctx.bind(zext(concat(*lanes), 64, 128), "(_ BitVec 128)")
            self.counted[result] = extract(63, 0, source)
            state.regs[a[0]] = result
        elif op == "addv8b":
            source = state.regs[a[1]]
            counted = self.counted.get(source)
            if counted is not None:
                shape = E.SHAPES.get(counted)
                if shape is not None and shape[0] == "zext" and shape[2] <= 32 and \
                        counted == zext(shape[1], shape[2], 64):
                    total = zext(E.popcount(shape[1], shape[2]), shape[2], 128)
                else:
                    total = zext(E.popcount(counted, 64), 64, 128)
                state.regs[a[0]] = ctx.bind(total, "(_ BitVec 128)")
                return
            total = bits(0, 8)
            for i in range(8):
                total = op2("bvadd", total, extract(8 * i + 7, 8 * i, source), 8)
            state.regs[a[0]] = ctx.bind(zext(total, 8, 128), "(_ BitVec 128)")

    def call(self, machine, state, path, insn):
        machine.violate(path, not_(E.eq_(extract(3, 0, state.regs["sp"], 64), bits(0, 4))))
        function = self.obj.by_address.get(insn.target)
        if function is None:
            name = self.obj.extern_name(insn.target) or f"{insn.target:#x}"
            if "panic" in name:
                machine.trap(path, "true")
                return []
            return self.external(machine, state, path, insn, name)
        marker = 0x7E00000000000000 + insn.addr % (1 << 48)
        state.regs["x30"] = bits(marker, 64)
        return [("call", path.alive, self.program(function), insn.next, state, marker)]

    def after_call(self, machine, state, edge):
        return state

    def fget(self, state, name, width):
        return extract(width - 1, 0, state.regs[name], 128)

    def fset(self, machine, state, name, value, width):
        state.regs[name] = machine.ctx.bind(zext(machine.ctx.bind(value, f"(_ BitVec {width})"), width, 128),
                                            "(_ BitVec 128)")

    def float_step(self, machine, state, insn):
        ctx = machine.ctx
        floats = theory(ctx.query)
        op = insn.op
        a = insn.a
        if op == "fp2":
            rd, rn, rm, kind, width = a
            value = floats.arithmetic(kind, self.fget(state, rn, width), self.fget(state, rm, width), width)
            self.fset(machine, state, rd, value, width)
        elif op == "fp1":
            rd, rn, kind, width, target = a
            source = self.fget(state, rn, width)
            value = floats.resize(source, width, target) if kind == "cvt" else floats.unary(kind, source, width)
            self.fset(machine, state, rd, value, target)
        elif op == "fmadd":
            rd, rn, rm, ra, width = a
            value = floats.fma(self.fget(state, rn, width), self.fget(state, rm, width), self.fget(state, ra, width),
                               width)
            self.fset(machine, state, rd, value, width)
        elif op == "fcmp":
            rn, rm, width = a
            right = bits(0, width) if rm is None else self.fget(state, rm, width)
            for name, value in fcmp_flags(floats, self.fget(state, rn, width), right, width).items():
                state.flags[name] = ctx.bind(value, "Bool")
        elif op == "fcsel":
            rd, rn, rm, cc, width = a
            value = ite(self.cond(state, cc), self.fget(state, rn, width), self.fget(state, rm, width))
            self.fset(machine, state, rd, value, width)
        elif op == "fmovi":
            rd, value, width = a
            self.fset(machine, state, rd, bits(value, width), width)
        else:
            rd, rn, signed_, source, width = a
            integer = self.get(state, rn, source)
            wide = (sext if signed_ else zext)(integer, source, 64)
            value = floats.from_signed(wide, width) if signed_ else floats.from_unsigned(wide, width)
            self.fset(machine, state, rd, value, width)

    def c_args(self, signature):
        places = []
        ints = floats = 0
        for ty in signature.params:
            if ty[0] == "float":
                places.append(f"v{floats}")
                floats += 1
            else:
                places.append(f"x{ints}")
                ints += 1
        if ints > 8 or floats > 8:
            raise Unsupported("unsupported_abi", f"{signature.name} takes stack arguments")
        return places

    def external(self, machine, state, path, insn, name):
        ctx = machine.ctx
        signature = self.opaque.lookup(name) if self.opaque is not None else None
        found = libm(name)
        if signature is None and found is None:
            raise Unsupported("external_call", name)
        if signature is not None and WORLD not in state.regs:
            raise Unsupported("external_call", f"{name} without a call trace")
        sp = E.num(state.regs[SP])
        if sp is not None and sp % 16:
            machine.violate(path, "true")
        outputs = {}
        if signature is None:
            kind, width = found
            values = [self.fget(state, f"v{i}", width) for i in range(3 if kind == "fma" else 1)]
            outputs["v0"] = (pure(ctx.query, kind, width, values), width)
        else:
            values = [extract(ty[1] - 1, 0, state.regs[place], 128 if place[0] == "v" else 64)
                      for place, ty in zip(self.c_args(signature), signature.params)]
            result, world = self.opaque.call(signature, state.regs[WORLD], values)
            state.regs[WORLD] = world
            if result is not None:
                outputs["v0" if signature.ret[0] == "float" else "x0"] = (result, signature.ret[1])
        for name in VOLATILE:
            state.regs[name] = ctx.fresh("(_ BitVec 64)", "c")
        for number in range(32):
            name = f"v{number}"
            if 8 <= number <= 15:
                high = ctx.fresh("(_ BitVec 64)", "c")
                state.regs[name] = ctx.bind(concat(high, extract(63, 0, state.regs[name])), "(_ BitVec 128)")
            else:
                state.regs[name] = ctx.fresh("(_ BitVec 128)", "c")
        for name, (value, width) in outputs.items():
            total = 128 if name[0] == "v" else 64
            if width < total:
                value = concat(ctx.fresh(f"(_ BitVec {total - width})", "c"), value)
            state.regs[name] = ctx.bind(value, self.sort(name))
        for flag in ("N", "Z", "C", "V"):
            state.flags[flag] = ctx.fresh("Bool", "u")
        return [("goto", path.alive, insn.next, state)]
