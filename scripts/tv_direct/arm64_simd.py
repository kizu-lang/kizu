from . import engine as E
from . import lanes as L
from .engine import Unsupported, bits, op2, extract, zext, sext, concat, ite

SAME = {
    (0, 0x10): "add", (1, 0x10): "sub", (0, 0x11): "cmtst", (1, 0x11): "cmpeq", (0, 0x06): "cmpgt",
    (1, 0x06): "cmphi", (0, 0x07): "cmpge", (1, 0x07): "cmphs", (0, 0x0C): "smax", (1, 0x0C): "umax",
    (0, 0x0D): "smin", (1, 0x0D): "umin", (0, 0x17): "addp", (0, 0x13): "mul", (0, 0x12): "mla",
    (1, 0x12): "mls",
}
LOGIC = {(0, 0): "and", (0, 1): "bic", (0, 2): "orr", (0, 3): "orn", (1, 0): "eor", (1, 1): "bsl", (1, 2): "bit",
         (1, 3): "bif"}
MISC = {(0, 0x09): "cmeq0", (0, 0x08): "cmgt0", (1, 0x08): "cmge0", (1, 0x09): "cmle0", (0, 0x0A): "cmlt0",
        (0, 0x02): "saddlp", (1, 0x02): "uaddlp", (0, 0x06): "sadalp", (1, 0x06): "uadalp", (0, 0x12): "xtn",
        (0, 0x05): "cnt", (1, 0x05): "not", (0, 0x0B): "abs", (1, 0x0B): "neg"}
ACROSS = {(0, 0x1B): "addv", (0, 0x03): "saddlv", (1, 0x03): "uaddlv", (0, 0x0A): "smaxv", (1, 0x0A): "umaxv",
          (0, 0x1A): "sminv", (1, 0x1A): "uminv"}
LONG = {(0, 0x0C): "smull", (1, 0x0C): "umull", (0, 0x08): "smlal", (1, 0x08): "umlal", (0, 0x00): "saddl",
        (1, 0x00): "uaddl"}


def field(word, hi, lo):
    return (word >> lo) & ((1 << (hi - lo + 1)) - 1)


def expand_imm(op, cmode, imm8):
    if cmode >> 1 in (0, 1, 2, 3):
        shift = 8 * (cmode >> 1)
        return 32, imm8 << shift, op, cmode & 1
    if cmode >> 1 in (4, 5):
        shift = 8 * ((cmode >> 1) & 1)
        return 16, imm8 << shift, op, cmode & 1
    if cmode >> 1 == 6:
        shift = 8 * ((cmode & 1) + 1)
        return 32, (imm8 << shift) | ((1 << shift) - 1), op, 0
    if cmode == 14 and op == 0:
        return 8, imm8, 0, 0
    if cmode == 14 and op == 1:
        value = 0
        for i in range(8):
            if imm8 >> i & 1:
                value |= 0xFF << (8 * i)
        return 64, value, 0, 0
    raise Unsupported("float_arith", f"fmov immediate cmode {cmode}")


def decode(word, addr, make):
    rd = field(word, 4, 0)
    rn = field(word, 9, 5)
    rm = field(word, 20, 16)
    q = field(word, 30, 30)
    u = field(word, 29, 29)
    size = field(word, 23, 22)
    total = 128 if q else 64
    lane = 8 << size
    vd, vn, vm = f"v{rd}", f"v{rn}", f"v{rm}"
    if word & 0xBFE0FC00 == 0x0E809400:
        return make("dot", ("udot" if u else "sdot", total, 32, vd, vn, vm))
    if word & 0x9F200400 == 0x0E200400:
        opcode = field(word, 15, 11)
        if opcode == 0x03:
            return make("logic", (LOGIC[(u, size)], total, 8, vd, vn, vm))
        kind = SAME.get((u, opcode))
        if kind is None or lane == 64 and kind in ("mul", "mla", "mls", "smax", "smin", "umax", "umin"):
            raise Unsupported("simd", f"three-same {word:#010x}")
        return make("same", (kind, total, lane, vd, vn, vm))
    if word & 0x9F3E0C00 == 0x0E200800:
        kind = MISC.get((u, field(word, 16, 12)))
        if kind is None:
            raise Unsupported("simd", f"two-reg misc {word:#010x}")
        return make("misc", (kind, total, lane, vd, vn, q))
    if word & 0x9F3E0C00 == 0x0E300800:
        kind = ACROSS.get((u, field(word, 16, 12)))
        if kind is None:
            raise Unsupported("simd", f"across lanes {word:#010x}")
        return make("across", (kind, total, lane, vd, vn))
    if word & 0x9FE08400 == 0x0E000400:
        imm5 = field(word, 20, 16)
        imm4 = field(word, 14, 11)
        op = field(word, 29, 29)
        if imm5 & 15 == 0:
            raise Unsupported("simd", f"copy {word:#010x}")
        shift = (imm5 & -imm5).bit_length() - 1
        lane = 8 << shift
        index = imm5 >> (shift + 1)
        if op == 1:
            return make("ins_lane", (lane, vd, index, vn, imm4 >> shift))
        if imm4 == 0:
            return make("dup_lane", (total, lane, vd, vn, index))
        if imm4 == 1:
            return make("dup", (total, lane, vd, f"x{rn}" if rn != 31 else "zr"))
        if imm4 == 3 and q:
            return make("ins", (lane, vd, index, f"x{rn}" if rn != 31 else "zr"))
        if imm4 in (5, 7):
            return make("mov_out", (lane, f"x{rd}" if rd != 31 else "zr", vn, index, imm4 == 5, q))
        raise Unsupported("simd", f"copy {word:#010x}")
    if word & 0x9FF80400 == 0x0F000400:
        op = field(word, 29, 29)
        cmode = field(word, 15, 12)
        imm8 = (field(word, 18, 16) << 5) | field(word, 9, 5)
        width, value, invert, combine = expand_imm(op, cmode, imm8)
        return make("movi", (total, width, vd, value, invert, combine))
    if word & 0x9F800400 == 0x0F000400:
        immh = field(word, 22, 19)
        immb = field(word, 18, 16)
        opcode = field(word, 15, 11)
        top = immh.bit_length() - 1
        lane = 8 << top
        raw = (immh << 3) | immb
        if opcode == 0x00:
            return make("shift", ("srl" if u else "sra", total, lane, vd, vn, 2 * lane - raw))
        if opcode == 0x0A and not u:
            return make("shift", ("sll", total, lane, vd, vn, raw - lane))
        if opcode == 0x10 and not u and not q:
            return make("shrn", (lane, vd, vn, 2 * lane - raw))
        if opcode == 0x14:
            return make("xtl", (u, q, lane, vd, vn, raw - lane))
        raise Unsupported("simd", f"shift immediate {word:#010x}")
    if word & 0xBFE08400 == 0x2E000000:
        return make("ext", (total, vd, vn, vm, field(word, 14, 11)))
    if word & 0xBFE09C00 == 0x0E000000:
        return make("tbl", (total, vd, vn, vm))
    if word & 0x9F200C00 == 0x0E200000:
        kind = LONG.get((u, field(word, 15, 12)))
        if kind is None:
            raise Unsupported("simd", f"three-different {word:#010x}")
        return make("long", (kind, q, lane, vd, vn, vm))
    return None


class Arm64Simd:
    def __init__(self, lifter):
        self.lifter = lifter
        self.products = {}

    def widen(self, part, lane, signed):
        found = self.products.get(part)
        if found is not None and found[0] == signed and 2 * lane == 32:
            return found[1]
        return (sext if signed else zext)(part, lane, 2 * lane)

    def get(self, state, name, total=128):
        return extract(total - 1, 0, state.regs[name], 128)

    def set(self, machine, state, name, value, total):
        state.regs[name] = machine.ctx.bind(zext(value, total, 128), "(_ BitVec 128)")

    def gpr(self, state, name, width):
        return extract(width - 1, 0, self.lifter.get(state, name), 64)

    def step(self, machine, state, insn):
        kind = insn.op[5:]
        a = insn.a
        ctx = machine.ctx
        if kind == "same":
            op, total, lane, vd, vn, vm = a
            x, y = self.get(state, vn, total), self.get(state, vm, total)
            if op == "addp":
                value = self.pairwise(concat(y, x), 2 * total, lane)
            elif op in ("mla", "mls"):
                product = L.binary("mul", x, y, total, lane)
                value = L.binary("add" if op == "mla" else "sub", self.get(state, vd, total), product, total, lane)
            else:
                value = L.binary(op, x, y, total, lane)
            self.set(machine, state, vd, value, total)
            return
        if kind == "logic":
            op, total, _, vd, vn, vm = a
            x, y, d = self.get(state, vn, total), self.get(state, vm, total), self.get(state, vd, total)
            value = {
                "and": lambda: op2("bvand", x, y, total), "orr": lambda: op2("bvor", x, y, total),
                "eor": lambda: op2("bvxor", x, y, total), "bic": lambda: L.binary("andnot", x, y, total, 8),
                "orn": lambda: op2("bvor", x, E.bnot(y, total), total), "bsl": lambda: L.select(d, x, y, total),
                "bit": lambda: L.select(y, x, d, total), "bif": lambda: L.select(y, d, x, total),
            }[op]()
            self.set(machine, state, vd, value, total)
            return
        if kind == "misc":
            self.misc(machine, state, *a)
            return
        if kind == "across":
            op, total, lane, vd, vn = a
            parts = L.split(self.get(state, vn, total), total, lane)
            if op in ("saddlv", "uaddlv"):
                extend = sext if op == "saddlv" else zext
                value = extend(parts[0], lane, 2 * lane)
                for part in parts[1:]:
                    value = op2("bvadd", value, extend(part, lane, 2 * lane), 2 * lane)
                self.set(machine, state, vd, value, 2 * lane)
                return
            if op == "addv":
                value = L.reduce("add", self.get(state, vn, total), total, lane)
            else:
                test = {"smaxv": "bvsgt", "umaxv": "bvugt", "sminv": "bvslt", "uminv": "bvult"}[op]
                value = parts[0]
                for part in parts[1:]:
                    value = ctx.bind(ite(f"({test} {part} {value})", part, value), f"(_ BitVec {lane})")
            self.set(machine, state, vd, value, lane)
            return
        if kind == "dup":
            total, lane, vd, rn = a
            self.set(machine, state, vd, L.splat(self.gpr(state, rn, lane), total, lane), total)
            return
        if kind == "dup_lane":
            total, lane, vd, vn, index = a
            scalar = L.split(self.get(state, vn), 128, lane)[index]
            self.set(machine, state, vd, L.splat(scalar, total, lane), total)
            return
        if kind == "ins":
            lane, vd, index, rn = a
            parts = L.split(self.get(state, vd), 128, lane)
            parts[index] = self.gpr(state, rn, lane)
            self.set(machine, state, vd, L.join(parts), 128)
            return
        if kind == "ins_lane":
            lane, vd, index, vn, source = a
            parts = L.split(self.get(state, vd), 128, lane)
            parts[index] = L.split(self.get(state, vn), 128, lane)[source]
            self.set(machine, state, vd, L.join(parts), 128)
            return
        if kind == "mov_out":
            lane, rd, vn, index, signed, q = a
            scalar = L.split(self.get(state, vn), 128, lane)[index]
            if signed:
                value = sext(scalar, lane, 64) if q else zext(sext(scalar, lane, 32), 32, 64)
            else:
                value = zext(scalar, lane, 64)
            self.lifter.put(machine, state, rd, ctx.bind(value))
            return
        if kind == "movi":
            total, width, vd, value, invert, combine = a
            if invert:
                value = ~value & ((1 << width) - 1)
            pattern = L.splat(bits(value, width), total, width)
            if combine:
                old = self.get(state, vd, total)
                pattern = op2("bvand" if invert else "bvor", old, pattern, total)
            self.set(machine, state, vd, pattern, total)
            return
        if kind == "shift":
            op, total, lane, vd, vn, amount = a
            self.set(machine, state, vd, L.shift(op, self.get(state, vn, total), amount, total, lane), total)
            return
        if kind == "shrn":
            lane, vd, vn, amount = a
            parts = L.split(self.get(state, vn), 128, 2 * lane)
            narrowed = [extract(lane - 1, 0, op2("bvlshr", part, bits(amount, 2 * lane), 2 * lane), 2 * lane)
                        for part in parts]
            self.set(machine, state, vd, L.join(narrowed), 64)
            return
        if kind == "xtl":
            unsigned, high, lane, vd, vn, amount = a
            parts = L.split(self.get(state, vn), 128, lane)
            chosen = parts[len(parts) // 2:] if high else parts[:len(parts) // 2]
            extend = zext if unsigned else sext
            widened = [op2("bvshl", extend(part, lane, 2 * lane), bits(amount, 2 * lane), 2 * lane) for part in chosen]
            self.set(machine, state, vd, L.join(widened), 128)
            return
        if kind == "ext":
            total, vd, vn, vm, index = a
            both = concat(self.get(state, vm, total), self.get(state, vn, total))
            moved = op2("bvlshr", both, bits(8 * index, 2 * total), 2 * total)
            self.set(machine, state, vd, extract(total - 1, 0, moved, 2 * total), total)
            return
        if kind == "tbl":
            total, vd, vn, vm = a
            value = L.table_lookup(self.get(state, vn), self.get(state, vm, total), total)
            self.set(machine, state, vd, value, total)
            return
        if kind == "long":
            op, high, lane, vd, vn, vm = a
            half = lambda name: L.split(self.get(state, name), 128, 64)[1 if high else 0]
            signed = op[0] == "s"
            extend = sext if signed else zext
            wide = max(2 * lane, 32)
            xs = [extend(x, lane, wide) for x in L.split(half(vn), 64, lane)]
            ys = [extend(y, lane, wide) for y in L.split(half(vm), 64, lane)]
            name = "bvadd" if op.endswith("addl") else "bvmul"
            products = [op2(name, x, y, wide) for x, y in zip(xs, ys)]
            parts = [extract(2 * lane - 1, 0, product, wide) for product in products]
            if op.endswith("mlal"):
                acc = L.split(self.get(state, vd), 128, 2 * lane)
                parts = [op2("bvadd", s, p, 2 * lane) for s, p in zip(acc, parts)]
            self.set(machine, state, vd, L.join(parts), 128)
            if name == "bvmul" and wide == 32 and not op.endswith("mlal"):
                for part, product in zip(L.split(self.get(state, vd), 128, 2 * lane), products):
                    self.products[part] = (signed, product)
            return
        if kind == "dot":
            op, total, _, vd, vn, vm = a
            signed = op == "sdot"
            value = L.dot4(self.get(state, vd, total), self.get(state, vn, total), self.get(state, vm, total), total,
                           signed, signed)
            self.set(machine, state, vd, ctx.bind(value, f"(_ BitVec {total})"), total)
            return
        raise Unsupported("simd", kind)

    def misc(self, machine, state, op, total, lane, vd, vn, q):
        x = self.get(state, vn, total)
        zero = bits(0, lane)
        if op.endswith("0"):
            test = {"cmeq0": "=", "cmgt0": "bvsgt", "cmge0": "bvsge", "cmle0": "bvsle", "cmlt0": "bvslt"}[op]
            value = L.map1(x, total, lane, lambda v: L.mask_lane(f"({test} {v} {zero})", lane))
        elif op in ("saddlp", "uaddlp", "sadalp", "uadalp"):
            signed = op[0] == "s"
            parts = L.split(x, total, lane)
            sums = [op2("bvadd", self.widen(parts[2 * i], lane, signed), self.widen(parts[2 * i + 1], lane, signed),
                        2 * lane) for i in range(len(parts) // 2)]
            if op.endswith("alp"):
                acc = L.split(self.get(state, vd, total), total, 2 * lane)
                sums = [op2("bvadd", s, t, 2 * lane) for s, t in zip(acc, sums)]
            value = L.join(sums)
        elif op == "xtn":
            narrow = L.join([extract(lane - 1, 0, part, 2 * lane) for part in L.split(self.get(state, vn), 128, 2 * lane)])
            if q:
                value = concat(narrow, self.get(state, vd, 64))
            else:
                value = narrow
                total = 64
        elif op == "cnt":
            value = L.map1(x, total, 8, lambda v: E.popcount(v, 8))
        elif op == "not":
            value = E.bnot(x, total)
        elif op == "neg":
            value = L.map1(x, total, lane, lambda v: op2("bvsub", zero, v, lane))
        else:
            value = L.map1(x, total, lane, lambda v: ite(f"(bvslt {v} {zero})", op2("bvsub", zero, v, lane), v))
        self.set(machine, state, vd, value, total)

    def pairwise(self, both, total, lane):
        parts = L.split(both, total, lane)
        return L.join([op2("bvadd", parts[2 * i], parts[2 * i + 1], lane) for i in range(len(parts) // 2)])
