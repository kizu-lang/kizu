from . import engine as E
from .engine import bits, ite, op2, extract, zext, sext, concat


def split(term, total, width):
    return [extract(width * i + width - 1, width * i, term, total) for i in range(total // width)]


def join(parts):
    return concat(*reversed(parts))


def map1(term, total, width, build):
    return join([build(lane) for lane in split(term, total, width)])


def map2(a, b, total, width, build):
    return join([build(x, y) for x, y in zip(split(a, total, width), split(b, total, width))])


def mask_lane(test, width):
    return ite(test, bits(-1, width), bits(0, width))


def binary(kind, a, b, total, width):
    if kind == "add":
        return map2(a, b, total, width, lambda x, y: op2("bvadd", x, y, width))
    if kind == "sub":
        return map2(a, b, total, width, lambda x, y: op2("bvsub", x, y, width))
    if kind == "mul":
        return map2(a, b, total, width, lambda x, y: op2("bvmul", x, y, width))
    if kind == "and":
        return op2("bvand", a, b, total)
    if kind == "or":
        return op2("bvor", a, b, total)
    if kind == "xor":
        return op2("bvxor", a, b, total)
    if kind == "andnot":
        return op2("bvand", a, E.bnot(b, total), total)
    if kind == "notand":
        return op2("bvand", E.bnot(a, total), b, total)
    if kind == "cmpeq":
        return map2(a, b, total, width, lambda x, y: mask_lane(op2("=", x, y, width), width))
    if kind in ("cmpgt", "cmphi", "cmpge", "cmphs"):
        test = {"cmpgt": "bvsgt", "cmphi": "bvugt", "cmpge": "bvsge", "cmphs": "bvuge"}[kind]
        return map2(a, b, total, width, lambda x, y: mask_lane(f"({test} {x} {y})", width))
    if kind == "cmtst":
        return map2(a, b, total, width,
                    lambda x, y: mask_lane(f"(not (= {op2('bvand', x, y, width)} {bits(0, width)}))", width))
    if kind in ("umin", "umax", "smin", "smax"):
        test = {"umin": "bvult", "umax": "bvugt", "smin": "bvslt", "smax": "bvsgt"}[kind]
        return map2(a, b, total, width, lambda x, y: ite(f"({test} {x} {y})", x, y))
    if kind in ("addus", "subus", "addss", "subss"):
        return map2(a, b, total, width, lambda x, y: saturate(kind, x, y, width))
    if kind == "avg":
        return map2(a, b, total, width, lambda x, y: extract(
            width, 1, op2("bvadd", op2("bvadd", zext(x, width, width + 1), zext(y, width, width + 1), width + 1),
                          bits(1, width + 1), width + 1)))
    raise E.Unsupported("unimplemented_opcode", f"lane op {kind}")


def saturate(kind, x, y, width):
    if kind == "addus":
        wide = op2("bvadd", zext(x, width, width + 1), zext(y, width, width + 1), width + 1)
        return ite(E.msb(wide, width + 1), bits(-1, width), extract(width - 1, 0, wide))
    if kind == "subus":
        return ite(f"(bvult {x} {y})", bits(0, width), op2("bvsub", x, y, width))
    wide = op2("bvadd" if kind == "addss" else "bvsub", sext(x, width, width + 1), sext(y, width, width + 1), width + 1)
    high = bits((1 << (width - 1)) - 1, width + 1)
    low = bits(-(1 << (width - 1)), width + 1)
    return ite(f"(bvsgt {wide} {high})", extract(width - 1, 0, high),
               ite(f"(bvslt {wide} {low})", extract(width - 1, 0, low), extract(width - 1, 0, wide)))


def shift(kind, a, amount, total, width):
    if amount >= width:
        if kind == "sra":
            return map1(a, total, width, lambda x: mask_lane(E.msb(x, width), width))
        return bits(0, total)
    name = {"sll": "bvshl", "srl": "bvlshr", "sra": "bvashr"}[kind]
    return map1(a, total, width, lambda x: op2(name, x, bits(amount, width), width))


def splat(scalar, total, width):
    return join([scalar] * (total // width))


def bitmask(a, total, width):
    lanes = split(a, total, width)
    return join([extract(width - 1, width - 1, lane) for lane in lanes])


def reduce(kind, a, total, width):
    lanes = split(a, total, width)
    name = {"add": "bvadd", "xor": "bvxor", "and": "bvand", "or": "bvor"}[kind]
    result = lanes[0]
    for lane in lanes[1:]:
        result = op2(name, result, lane, width)
    return result


def shuffle_bytes(table, index, total, zero_high=True, limit=16):
    out = []
    groups = split(table, total, 128)
    for position, choice in enumerate(split(index, total, 8)):
        group = split(groups[position // 16], 128, 8)
        value = bits(0, 8)
        for entry in reversed(range(16)):
            key = op2("bvand", choice, bits(15, 8), 8) if zero_high else choice
            value = ite(op2("=", key, bits(entry, 8), 8), group[entry], value)
        if zero_high:
            value = ite(E.msb(choice, 8), bits(0, 8), value)
        out.append(value)
    return join(out)


def table_lookup(table, index, total):
    out = []
    entries = split(table, 128, 8)
    for choice in split(index, total, 8):
        value = bits(0, 8)
        for entry in reversed(range(16)):
            value = ite(op2("=", choice, bits(entry, 8), 8), entries[entry], value)
        out.append(value)
    return join(out)


def sad(a, b, total):
    out = []
    left = split(a, total, 8)
    right = split(b, total, 8)
    for group in range(total // 64):
        terms = []
        for i in range(8):
            x = left[8 * group + i]
            y = right[8 * group + i]
            terms.append(zext(ite(f"(bvuge {x} {y})", op2("bvsub", x, y, 8), op2("bvsub", y, x, 8)), 8, 64))
        total_term = terms[0]
        for term in terms[1:]:
            total_term = op2("bvadd", total_term, term, 64)
        out.append(total_term)
    return join(out)


def dot4(acc, a, b, total, a_signed, b_signed):
    out = []
    left = split(a, total, 8)
    right = split(b, total, 8)
    lanes = split(acc, total, 32) if acc is not None else [bits(0, 32)] * (total // 32)
    for k, start in enumerate(lanes):
        result = start
        for j in range(4):
            x = (sext if a_signed else zext)(left[4 * k + j], 8, 32)
            y = (sext if b_signed else zext)(right[4 * k + j], 8, 32)
            result = op2("bvadd", result, op2("bvmul", x, y, 32), 32)
        out.append(result)
    return join(out)


def widen(a, total, width, signed, half):
    lanes = split(a, total, width)
    count = len(lanes) // 2
    chosen = lanes[count * half:count * (half + 1)]
    return join([(sext if signed else zext)(lane, width, 2 * width) for lane in chosen])


def select(mask, on_true, on_false, total):
    return op2("bvor", op2("bvand", on_true, mask, total), op2("bvand", on_false, E.bnot(mask, total), total), total)


def byte_blend(mask, on_true, on_false, total):
    return join([ite(E.msb(m, 8), t, f) for m, t, f in
                 zip(split(mask, total, 8), split(on_true, total, 8), split(on_false, total, 8))])
