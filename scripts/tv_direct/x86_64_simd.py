from dataclasses import dataclass

from . import engine as E
from . import lanes as L
from .engine import Unsupported, bits, op2, extract, zext, sext, concat, ite, not_

BIN = {
    (1, 1, 0xFC): ("add", 8), (1, 1, 0xFD): ("add", 16), (1, 1, 0xFE): ("add", 32), (1, 1, 0xD4): ("add", 64),
    (1, 1, 0xF8): ("sub", 8), (1, 1, 0xF9): ("sub", 16), (1, 1, 0xFA): ("sub", 32), (1, 1, 0xFB): ("sub", 64),
    (1, 1, 0xDB): ("and", 64), (1, 1, 0xDF): ("notand", 64), (1, 1, 0xEB): ("or", 64), (1, 1, 0xEF): ("xor", 64),
    (1, 0, 0x54): ("and", 64), (1, 0, 0x55): ("notand", 64), (1, 0, 0x56): ("or", 64), (1, 0, 0x57): ("xor", 64),
    (1, 1, 0x54): ("and", 64), (1, 1, 0x55): ("notand", 64), (1, 1, 0x56): ("or", 64), (1, 1, 0x57): ("xor", 64),
    (1, 1, 0x74): ("cmpeq", 8), (1, 1, 0x75): ("cmpeq", 16), (1, 1, 0x76): ("cmpeq", 32), (2, 1, 0x29): ("cmpeq", 64),
    (1, 1, 0x64): ("cmpgt", 8), (1, 1, 0x65): ("cmpgt", 16), (1, 1, 0x66): ("cmpgt", 32), (2, 1, 0x37): ("cmpgt", 64),
    (1, 1, 0xDA): ("umin", 8), (1, 1, 0xDE): ("umax", 8), (1, 1, 0xEA): ("smin", 16), (1, 1, 0xEE): ("smax", 16),
    (2, 1, 0x38): ("smin", 8), (2, 1, 0x3C): ("smax", 8), (2, 1, 0x39): ("smin", 32), (2, 1, 0x3D): ("smax", 32),
    (2, 1, 0x3A): ("umin", 16), (2, 1, 0x3E): ("umax", 16), (2, 1, 0x3B): ("umin", 32), (2, 1, 0x3F): ("umax", 32),
    (2, 1, 0x40): ("mul", 32), (1, 1, 0xD5): ("mul", 16),
    (1, 1, 0xDC): ("addus", 8), (1, 1, 0xDD): ("addus", 16), (1, 1, 0xD8): ("subus", 8), (1, 1, 0xD9): ("subus", 16),
    (1, 1, 0xEC): ("addss", 8), (1, 1, 0xED): ("addss", 16), (1, 1, 0xE8): ("subss", 8), (1, 1, 0xE9): ("subss", 16),
    (1, 1, 0xE0): ("avg", 8), (1, 1, 0xE3): ("avg", 16),
    (1, 1, 0xF5): ("maddwd", 32), (1, 1, 0xF6): ("sad", 64), (1, 1, 0xF4): ("muludq", 64),
    (2, 1, 0x00): ("pshufb", 8), (2, 1, 0x01): ("hadd", 16), (2, 1, 0x02): ("hadd", 32),
    (1, 1, 0x60): ("unpackl", 8), (1, 1, 0x61): ("unpackl", 16), (1, 1, 0x62): ("unpackl", 32),
    (1, 1, 0x6C): ("unpackl", 64), (1, 1, 0x68): ("unpackh", 8), (1, 1, 0x69): ("unpackh", 16),
    (1, 1, 0x6A): ("unpackh", 32), (1, 1, 0x6D): ("unpackh", 64),
}
EVEX_MASK_RESULT = {(1, 1, 0x74), (1, 1, 0x75), (1, 1, 0x76), (2, 1, 0x29), (1, 1, 0x64), (1, 1, 0x65), (1, 1, 0x66),
                    (2, 1, 0x37)}
SHIFT_IMM = {0x71: 16, 0x72: 32, 0x73: 64}
SHIFT_GROUP = {2: "srl", 4: "sra", 6: "sll"}
SHIFT_REG = {0xD1: ("srl", 16), 0xD2: ("srl", 32), 0xD3: ("srl", 64), 0xE1: ("sra", 16), 0xE2: ("sra", 32),
             0xF1: ("sll", 16), 0xF2: ("sll", 32), 0xF3: ("sll", 64)}
EXTEND = {0: (8, 16), 1: (8, 32), 2: (8, 64), 3: (16, 32), 4: (16, 64), 5: (32, 64)}
BROADCAST = {0x58: 32, 0x59: 64, 0x78: 8, 0x79: 16, 0x18: 32, 0x19: 64}
GPR_BROADCAST = {0x7A: 8, 0x7B: 16}
FLOAT = set(range(0x51, 0x60)) | set(range(0x2A, 0x30)) | {0x14, 0x15, 0x16, 0x17, 0x12, 0x13, 0xC2, 0xC6, 0x5B}


@dataclass(frozen=True)
class Vop:
    form: str
    kind: str
    lane: int
    length: int
    enc: str
    dst: tuple
    srcs: tuple
    imm: int = 0


def misaligned(at, size):
    return not_(op2("=", op2("bvand", at, bits(size - 1, 64), 64), bits(0, 64), 64))


def vector(number):
    return ("xmm", number)


class Fields:
    def __init__(self, enc, vmap, pp, length, vvvv, w, extend_reg=0, extend_rm=0):
        self.enc = enc
        self.map = vmap
        self.pp = pp
        self.length = length
        self.vvvv = vvvv
        self.w = w
        self.extend_reg = extend_reg
        self.extend_rm = extend_rm


def modrm(d, f, size, scale):
    mod = d.data[d.i] >> 6 if d.i < len(d.data) else 0
    reg_field, m = d.modrm(16)
    reg_field |= f.extend_reg
    if m[0] == "reg":
        return reg_field, vector(m[1] | f.extend_rm), ("reg", m[1], 8, False)
    disp = m[4] * scale if f.enc == "evex" and mod == 1 else m[4]
    return reg_field, ("mem", m[1], m[2], m[3], disp, size), None


def decode(d, f, op, make):
    key = (f.map, f.pp, op)
    length = f.length
    full = length // 8
    first = f.vvvv if f.enc != "sse" else None

    def build(form, kind, lane, dst, srcs, imm=0):
        insn = make(d, "vec", (Vop(form, kind, lane, length, f.enc, dst, tuple(srcs), imm),), full)
        return insn

    if f.enc == "evex" and key in EVEX_MASK_RESULT:
        d.modrm(16)
        raise Unsupported("simd", "evex compare into a mask register")
    if key in BIN:
        kind, lane = BIN[key]
        reg_field, rm, _ = modrm(d, f, full, full)
        dst = vector(reg_field)
        return build("bin", kind, lane, dst, [vector(first) if first is not None else dst, rm])
    if f.map == 1 and f.pp == 1 and op in SHIFT_IMM:
        reg_field, rm, _ = modrm(d, f, full, full)
        group = reg_field & 7
        amount = d.imm(1, False)
        dst = vector(first) if first is not None else rm
        if op == 0x73 and group in (3, 7):
            return build("byteshift", "srl" if group == 3 else "sll", 128, dst, [rm], amount)
        kind = SHIFT_GROUP.get(group)
        if kind is None or (op == 0x73 and kind == "sra"):
            raise Unsupported("simd", f"shift group {op:02x} /{group}")
        return build("shift", kind, SHIFT_IMM[op], dst, [rm], amount)
    if f.map == 1 and f.pp == 1 and op in SHIFT_REG:
        kind, lane = SHIFT_REG[op]
        reg_field, rm, _ = modrm(d, f, 16, 16)
        dst = vector(reg_field)
        return build("shiftv", kind, lane, dst, [vector(first) if first is not None else dst, rm])
    if f.map == 1 and op == 0x70 and f.pp in (1, 2, 3):
        reg_field, rm, _ = modrm(d, f, full, full)
        kind = {1: "pshufd", 2: "pshufhw", 3: "pshuflw"}[f.pp]
        return build("pshuf", kind, 32, vector(reg_field), [rm], d.imm(1, False))
    if f.map == 1 and f.pp == 1 and op == 0xD7:
        reg_field, rm, _ = modrm(d, f, full, full)
        return build("movmsk", "pmovmskb", 8, ("reg", reg_field & 15, 4, False), [rm])
    if f.map == 2 and f.pp == 1 and (0x20 <= op <= 0x25 or 0x30 <= op <= 0x35):
        source, target = EXTEND[op & 7]
        size = full * source // target
        reg_field, rm, _ = modrm(d, f, size, size)
        return build("extend", "sext" if op < 0x30 else "zext", target, vector(reg_field), [rm], source)
    if f.map == 2 and f.pp == 1 and op == 0x17:
        reg_field, rm, _ = modrm(d, f, full, full)
        return build("ptest", "ptest", 64, None, [vector(reg_field), rm])
    if f.map == 2 and f.pp == 1 and op in BROADCAST and f.enc != "sse":
        lane = BROADCAST[op]
        reg_field, rm, _ = modrm(d, f, lane // 8, lane // 8)
        return build("bcast", "splat", lane, vector(reg_field), [rm])
    if f.map == 2 and f.pp == 1 and f.enc == "evex" and op in (0x7A, 0x7B, 0x7C):
        lane = GPR_BROADCAST.get(op, 64 if f.w else 32)
        reg_field, rm, gpr = modrm(d, f, 8, 8)
        if gpr is None:
            raise Unsupported("simd", "broadcast from memory")
        return build("bcast_gpr", "splat", lane, vector(reg_field), [gpr])
    if f.map == 3 and f.pp == 1 and op in (0x38, 0x18, 0x3A, 0x1A) and f.enc != "sse":
        part = 256 if op in (0x3A, 0x1A) else 128
        reg_field, rm, _ = modrm(d, f, part // 8, part // 8)
        return build("insert", "insert", part, vector(reg_field), [vector(first), rm], d.imm(1, False))
    if f.map == 3 and f.pp == 1 and op in (0x39, 0x19, 0x3B, 0x1B) and f.enc != "sse":
        part = 256 if op in (0x3B, 0x1B) else 128
        reg_field, rm, _ = modrm(d, f, part // 8, part // 8)
        return build("extract", "extract", part, rm, [vector(reg_field)], d.imm(1, False))
    if f.map == 3 and f.pp == 1 and op == 0x46 and f.enc == "vex":
        reg_field, rm, _ = modrm(d, f, full, full)
        return build("perm2", "perm2", 128, vector(reg_field), [vector(first), rm], d.imm(1, False))
    if f.map == 3 and f.pp == 1 and op == 0x00 and f.enc == "vex" and f.w:
        reg_field, rm, _ = modrm(d, f, full, full)
        return build("permq", "permq", 64, vector(reg_field), [rm], d.imm(1, False))
    if f.map == 3 and f.pp == 1 and op == 0x4C and f.enc == "vex" and not f.w:
        reg_field, rm, _ = modrm(d, f, full, full)
        mask = d.imm(1, False) >> 4
        return build("blendv", "blendv", 8, vector(reg_field), [vector(first), rm, vector(mask)])
    if f.map == 2 and f.pp == 1 and op == 0x50 and f.enc != "sse":
        reg_field, rm, _ = modrm(d, f, full, full)
        return build("dot", "dpbusd", 32, vector(reg_field), [vector(reg_field), vector(first), rm])
    if f.map == 1 and op in (0x6F, 0x7F) and (f.pp in (1, 2) or (f.enc == "evex" and f.pp == 3)):
        reg_field, rm, _ = modrm(d, f, full, full)
        aligned = f.pp == 1
        if op == 0x6F:
            return build("mov", "aligned" if aligned else "plain", 0, vector(reg_field), [rm])
        return build("mov", "aligned" if aligned else "plain", 0, rm, [vector(reg_field)])
    if f.map == 1 and op in (0x10, 0x11, 0x28, 0x29) and f.pp in (0, 1) and (f.length > 128 or f.enc == "evex"):
        reg_field, rm, _ = modrm(d, f, full, full)
        aligned = op in (0x28, 0x29)
        if op in (0x10, 0x28):
            return build("mov", "aligned" if aligned else "plain", 0, vector(reg_field), [rm])
        return build("mov", "aligned" if aligned else "plain", 0, rm, [vector(reg_field)])
    d.modrm(16)
    if f.map == 1 and op in FLOAT or (f.map == 2 and op in (0x98, 0x99, 0xA8, 0xA9, 0xB8, 0xB9)):
        raise Unsupported("float_arith", f"{f.enc} map {f.map} {op:02x}")
    raise Unsupported("simd", f"{f.enc} map {f.map} pp {f.pp} {op:02x}")


class X86Simd:
    def __init__(self, lifter):
        self.lifter = lifter
        self.width = lifter.vector_bits

    def get(self, state, number, total):
        return extract(total - 1, 0, state.regs[f"xmm{number}"], self.width)

    def set(self, machine, state, number, value, total, enc):
        width = self.width
        if total >= width:
            full = extract(width - 1, 0, value, total) if total > width else value
        elif enc == "sse" and width > 128:
            old = state.regs[f"xmm{number}"]
            low = value if total == 128 else concat(extract(127, total, old, width), value)
            full = concat(extract(width - 1, 128, old, width), low)
        else:
            full = zext(value, total, width)
        state.regs[f"xmm{number}"] = machine.ctx.bind(full, f"(_ BitVec {width})")

    def legacy_set(self, machine, state, number, value, total):
        old = state.regs[f"xmm{number}"]
        merged = value if total >= 128 else concat(extract(127, total, old, self.width), value)
        self.set(machine, state, number, merged, 128, "sse")

    def read(self, machine, state, path, insn, operand, total, aligned=False):
        if operand[0] == "xmm":
            return self.get(state, operand[1], total)
        lifter = self.lifter
        at = lifter.address(machine, state, insn, operand)
        if aligned:
            machine.trap(path, misaligned(at, total // 8))
        return lifter.load(machine, state, path, at, total // 8)

    def write(self, machine, state, path, insn, operand, value, total, enc, aligned=False):
        if operand[0] == "xmm":
            self.set(machine, state, operand[1], value, total, enc)
            return
        lifter = self.lifter
        at = lifter.address(machine, state, insn, operand)
        if aligned:
            machine.trap(path, misaligned(at, total // 8))
        lifter.store(machine, state, path, at, value, total // 8)

    def dirty(self, state, v):
        if v.enc != "sse" and v.length > 128:
            state.flags["YD"] = "true"

    def vzeroupper(self, machine, state):
        if self.width > 128:
            for number in range(16):
                self.set(machine, state, number, self.get(state, number, 128), 128, "vex")
        state.flags["YD"] = "false"

    def step(self, machine, state, path, insn):
        v = insn.ops[0]
        self.dirty(state, v)
        total = v.length
        sse = v.enc == "sse"
        legacy_aligned = sse
        ctx = machine.ctx
        if v.form == "bin":
            a = self.get(state, v.srcs[0][1], total)
            b = self.read(machine, state, path, insn, v.srcs[1], total, legacy_aligned)
            self.set(machine, state, v.dst[1], ctx.bind(self.binary(v.kind, a, b, total, v.lane),
                                                        f"(_ BitVec {total})"), total, v.enc)
            return
        if v.form == "shift":
            source = self.get(state, v.srcs[0][1], total)
            self.set(machine, state, v.dst[1], L.shift(v.kind, source, v.imm, total, v.lane), total, v.enc)
            return
        if v.form == "byteshift":
            source = self.get(state, v.srcs[0][1], total)
            amount = min(v.imm, 16) * 8
            name = "bvlshr" if v.kind == "srl" else "bvshl"
            value = L.map1(source, total, 128, lambda x: op2(name, x, bits(amount, 128), 128))
            self.set(machine, state, v.dst[1], value, total, v.enc)
            return
        if v.form == "shiftv":
            source = self.get(state, v.srcs[0][1], total)
            count = extract(63, 0, self.read(machine, state, path, insn, v.srcs[1], 128, legacy_aligned), 128)
            count = ctx.bind(count)
            self.set(machine, state, v.dst[1], ctx.bind(self.shift_by(v.kind, source, count, total, v.lane),
                                                        f"(_ BitVec {total})"), total, v.enc)
            return
        if v.form == "pshuf":
            source = self.read(machine, state, path, insn, v.srcs[0], total, legacy_aligned)
            self.set(machine, state, v.dst[1], self.shuffle(v.kind, source, total, v.imm), total, v.enc)
            return
        if v.form == "movmsk":
            source = self.get(state, v.srcs[0][1], total)
            mask = zext(L.bitmask(source, total, 8), total // 8, 32)
            self.lifter.set_gp(machine, state, v.dst, ctx.bind(mask, "(_ BitVec 32)"))
            return
        if v.form == "extend":
            size = total * v.imm // v.lane
            source = self.read(machine, state, path, insn, v.srcs[0], size)
            extend = sext if v.kind == "sext" else zext
            value = L.join([extend(x, v.imm, v.lane) for x in L.split(source, size, v.imm)])
            self.set(machine, state, v.dst[1], value, total, v.enc)
            return
        if v.form == "ptest":
            a = self.get(state, v.srcs[0][1], total)
            b = self.read(machine, state, path, insn, v.srcs[1], total, legacy_aligned)
            state.flags["ZF"] = ctx.bind(op2("=", op2("bvand", a, b, total), bits(0, total), total), "Bool")
            state.flags["CF"] = ctx.bind(op2("=", op2("bvand", E.bnot(a, total), b, total), bits(0, total), total),
                                         "Bool")
            for name in ("SF", "OF", "PF"):
                state.flags[name] = "false"
            state.extra.pop("sign_of", None)
            return
        if v.form == "bcast":
            scalar = self.read(machine, state, path, insn, v.srcs[0], v.lane)
            self.set(machine, state, v.dst[1], L.splat(ctx.bind(scalar, f"(_ BitVec {v.lane})"), total, v.lane),
                     total, v.enc)
            return
        if v.form == "bcast_gpr":
            scalar = extract(v.lane - 1, 0, self.lifter.gp(state, v.srcs[0]), 64)
            self.set(machine, state, v.dst[1], L.splat(ctx.bind(scalar, f"(_ BitVec {v.lane})"), total, v.lane),
                     total, v.enc)
            return
        if v.form == "insert":
            base = L.split(self.get(state, v.srcs[0][1], total), total, v.lane)
            index = v.imm & (total // v.lane - 1)
            base[index] = self.read(machine, state, path, insn, v.srcs[1], v.lane)
            self.set(machine, state, v.dst[1], L.join(base), total, v.enc)
            return
        if v.form == "extract":
            source = L.split(self.get(state, v.srcs[0][1], total), total, v.lane)
            part = source[v.imm & (total // v.lane - 1)]
            self.write(machine, state, path, insn, v.dst, part, v.lane, v.enc)
            return
        if v.form == "perm2":
            a = L.split(self.get(state, v.srcs[0][1], 256), 256, 128)
            b = L.split(self.read(machine, state, path, insn, v.srcs[1], 256), 256, 128)
            choices = a + b
            parts = []
            for half in range(2):
                control = v.imm >> (4 * half)
                parts.append(bits(0, 128) if control & 8 else choices[control & 3])
            self.set(machine, state, v.dst[1], L.join(parts), 256, v.enc)
            return
        if v.form == "permq":
            source = L.split(self.read(machine, state, path, insn, v.srcs[0], 256), 256, 64)
            value = L.join([source[(v.imm >> (2 * i)) & 3] for i in range(4)])
            self.set(machine, state, v.dst[1], value, 256, v.enc)
            return
        if v.form == "blendv":
            on_false = self.get(state, v.srcs[0][1], total)
            on_true = self.read(machine, state, path, insn, v.srcs[1], total)
            mask = self.get(state, v.srcs[2][1], total)
            self.set(machine, state, v.dst[1], L.byte_blend(mask, on_true, on_false, total), total, v.enc)
            return
        if v.form == "dot":
            acc = self.get(state, v.srcs[0][1], total)
            a = self.get(state, v.srcs[1][1], total)
            b = self.read(machine, state, path, insn, v.srcs[2], total)
            self.set(machine, state, v.dst[1], ctx.bind(L.dot4(acc, a, b, total, False, True),
                                                        f"(_ BitVec {total})"), total, v.enc)
            return
        if v.form == "mov":
            aligned = v.kind == "aligned"
            value = self.read(machine, state, path, insn, v.srcs[0], total, aligned)
            self.write(machine, state, path, insn, v.dst, value, total, v.enc, aligned)
            return
        raise Unsupported("simd", v.form)

    def binary(self, kind, a, b, total, lane):
        if kind == "maddwd":
            left = L.split(a, total, 16)
            right = L.split(b, total, 16)
            out = []
            for i in range(total // 32):
                terms = [op2("bvmul", sext(left[2 * i + j], 16, 32), sext(right[2 * i + j], 16, 32), 32)
                         for j in range(2)]
                out.append(op2("bvadd", terms[0], terms[1], 32))
            return L.join(out)
        if kind == "muludq":
            return L.map2(a, b, total, 64, lambda x, y: op2("bvmul", zext(extract(31, 0, x), 32, 64),
                                                            zext(extract(31, 0, y), 32, 64), 64))
        if kind == "sad":
            return L.sad(a, b, total)
        if kind == "pshufb":
            return L.shuffle_bytes(a, b, total)
        if kind in ("hadd", "unpackl", "unpackh"):
            out = []
            for group_a, group_b in zip(L.split(a, total, 128), L.split(b, total, 128)):
                x = L.split(group_a, 128, lane)
                y = L.split(group_b, 128, lane)
                half = len(x) // 2
                if kind == "hadd":
                    parts = [op2("bvadd", s[2 * i], s[2 * i + 1], lane) for s in (x, y) for i in range(half)]
                else:
                    start = 0 if kind == "unpackl" else half
                    parts = [item for i in range(start, start + half) for item in (x[i], y[i])]
                out.append(L.join(parts))
            return L.join(out)
        return L.binary(kind, a, b, total, lane)

    def shift_by(self, kind, source, count, total, lane):
        name = {"sll": "bvshl", "srl": "bvlshr", "sra": "bvashr"}[kind]
        large = f"(bvugt {count} {bits(lane - 1, 64)})"
        narrow = extract(lane - 1, 0, count, 64) if lane < 64 else count

        def one(x):
            over = L.mask_lane(E.msb(x, lane), lane) if kind == "sra" else bits(0, lane)
            return ite(large, over, op2(name, x, narrow, lane))
        return L.map1(source, total, lane, one)

    def shuffle(self, kind, source, total, imm):
        out = []
        for group in L.split(source, total, 128):
            if kind == "pshufd":
                words = L.split(group, 128, 32)
                out.append(L.join([words[(imm >> (2 * i)) & 3] for i in range(4)]))
                continue
            words = L.split(group, 128, 16)
            base = 0 if kind == "pshuflw" else 4
            picked = [words[base + ((imm >> (2 * i)) & 3)] for i in range(4)]
            words = picked + words[4:] if base == 0 else words[:4] + picked
            out.append(L.join(words))
        return L.join(out)

    def move(self, machine, state, path, insn):
        ctx = machine.ctx
        op = insn.op
        vex = insn.vex
        enc = "vex" if vex else "sse"
        dst, src = insn.ops[0], insn.ops[-1]
        if op in ("xxor", "vxor"):
            left = insn.ops[1] if op == "vxor" else dst
            if left == src:
                value = bits(0, 128)
            else:
                value = ctx.bind(op2("bvxor", self.get(state, left[1], 128),
                                     self.read(machine, state, path, insn, src, 128, not vex), 128),
                                 "(_ BitVec 128)")
            self.set(machine, state, dst[1], value, 128, enc)
            return
        if op == "movd_in":
            value = self.lifter.read(machine, state, path, insn, src)
            self.set(machine, state, dst[1], zext(value, 8 * insn.width, 128), 128, enc)
            return
        if op == "movd_out":
            self.lifter.write(machine, state, path, insn, dst, self.get(state, src[1], 8 * insn.width))
            return
        if op == "movq_low":
            value = self.read(machine, state, path, insn, src, 64)
            self.set(machine, state, dst[1], zext(value, 64, 128), 128, enc)
            return
        if op == "movq_store":
            value = self.get(state, src[1], 64)
            if dst[0] == "xmm":
                self.set(machine, state, dst[1], zext(value, 64, 128), 128, enc)
            else:
                self.lifter.store(machine, state, path, self.lifter.address(machine, state, insn, dst), value, 8)
            return
        width = 8 * insn.width
        if dst[0] == "xmm":
            if src[0] == "xmm":
                value = self.get(state, src[1], width)
                if width == 128 or vex:
                    self.set(machine, state, dst[1], value, width, enc)
                else:
                    self.legacy_set(machine, state, dst[1], value, width)
                return
            at = self.lifter.address(machine, state, insn, src)
            if insn.cc:
                machine.trap(path, misaligned(at, width // 8))
            value = self.lifter.load(machine, state, path, at, width // 8)
            self.set(machine, state, dst[1], zext(ctx.bind(value, f"(_ BitVec {width})"), width, 128), 128, enc)
            return
        value = self.get(state, src[1], width)
        at = self.lifter.address(machine, state, insn, dst)
        if insn.cc:
            machine.trap(path, misaligned(at, width // 8))
        self.lifter.store(machine, state, path, at, value, width // 8)
