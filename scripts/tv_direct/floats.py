from . import engine as E
from .engine import Unsupported, bits, or_, not_, ite, op2, zext, sext

ARITHMETIC = ("add", "sub", "mul", "div")
COMMUTATIVE = ("add", "mul")
UNARY = ("sqrt", "floor", "ceil", "trunc")


def sort(width):
    return f"(_ BitVec {width})"


def sign(width):
    return 1 << (width - 1)


def magnitude(width):
    return sign(width) - 1


def infinity(width):
    return 0x7FF0000000000000 if width == 64 else 0x7F800000


def two(width):
    return 0x4000000000000000 if width == 64 else 0x40000000


class Floats:
    def __init__(self, query):
        self.query = query
        self.ready = set()

    def define(self, key, lines):
        if key in self.ready:
            return
        self.ready.add(key)
        for line in lines:
            self.query.charge(line)

    def order(self, width):
        w = width
        s = sort(w)
        self.define(("order", w), [
            f"(define-fun fp_nan{w} ((a {s})) Bool (bvugt (bvand a {bits(magnitude(w), w)}) {bits(infinity(w), w)}))",
            f"(define-fun fp_key{w} ((a {s})) {s} (ite (= ((_ extract {w - 1} {w - 1}) a) #b1) "
            f"(bvneg (bvand a {bits(magnitude(w), w)})) (bvand a {bits(magnitude(w), w)})))",
            f"(define-fun fp_cmp_uo{w} ((a {s}) (b {s})) Bool (or (fp_nan{w} a) (fp_nan{w} b)))",
            f"(define-fun fp_cmp_lt{w} ((a {s}) (b {s})) Bool (and (not (fp_cmp_uo{w} a b)) "
            f"(bvslt (fp_key{w} a) (fp_key{w} b))))",
            f"(define-fun fp_cmp_eq{w} ((a {s}) (b {s})) Bool (and (not (fp_cmp_uo{w} a b)) "
            f"(= (fp_key{w} a) (fp_key{w} b))))",
        ])

    def function(self, name, arguments, result):
        self.define(("fn", name), [f"(declare-fun {name} ({' '.join(arguments)}) {result})"])
        return name

    def commuted(self, a, b, apply, width):
        if a == b:
            return self.bind(apply(a, b), width)
        left, right = E.num(a), E.num(b)
        if left is not None and right is not None:
            return self.bind(apply(a, b) if left <= right else apply(b, a), width)
        term = self.bind(apply(a, b), width)
        self.query.charge(f"(assert (= {term} {apply(b, a)}))")
        return term

    def bind(self, term, width):
        return self.query.bind(term, sort(width))

    def arithmetic(self, kind, a, b, width):
        if kind not in ARITHMETIC:
            raise Unsupported("float_arith", f"binary {kind}")
        if kind == "mul" and b == bits(two(width), width):
            kind, b = "add", a
        elif kind == "mul" and a == bits(two(width), width):
            kind, a = "add", b
        name = self.function(f"fp_{kind}{width}", [sort(width)] * 2, sort(width))
        if kind not in COMMUTATIVE:
            return self.bind(f"({name} {a} {b})", width)
        return self.commuted(a, b, lambda x, y: f"({name} {x} {y})", width)

    def fma(self, a, b, c, width):
        name = self.function(f"fp_fma{width}", [sort(width)] * 3, sort(width))
        return self.commuted(a, b, lambda x, y: f"({name} {x} {y} {c})", width)

    def unary(self, kind, a, width):
        if kind == "neg":
            return op2("bvxor", a, bits(sign(width), width), width)
        if kind == "abs":
            return op2("bvand", a, bits(magnitude(width), width), width)
        if kind not in UNARY:
            raise Unsupported("float_arith", f"unary {kind}")
        name = self.function(f"fp_{kind}{width}", [sort(width)], sort(width))
        return self.bind(f"({name} {a})", width)

    def less(self, a, b, width):
        self.order(width)
        return f"(fp_cmp_lt{width} {a} {b})"

    def equal(self, a, b, width):
        self.order(width)
        return f"(fp_cmp_eq{width} {a} {b})"

    def unordered(self, a, b, width):
        self.order(width)
        return f"(fp_cmp_uo{width} {a} {b})"

    def compare(self, operator, a, b, width):
        if operator == "<":
            return self.less(a, b, width)
        if operator == ">":
            return self.less(b, a, width)
        if operator == "<=":
            return or_(self.less(a, b, width), self.equal(a, b, width))
        if operator == ">=":
            return or_(self.less(b, a, width), self.equal(a, b, width))
        if operator == "==":
            return self.equal(a, b, width)
        if operator == "!=":
            return not_(self.equal(a, b, width))
        raise Unsupported("float_arith", f"compare {operator}")

    def from_signed(self, value, width):
        name = self.function(f"fp_sitofp{width}", [sort(64)], sort(width))
        return self.bind(f"({name} {value})", width)

    def from_unsigned(self, value, width):
        name = self.function(f"fp_uitofp{width}", [sort(64)], sort(width))
        signed_ = self.from_signed(value, width)
        if nonnegative(value):
            return signed_
        return self.bind(ite(f"(bvslt {value} {bits(0, 64)})", f"({name} {value})", signed_), width)

    def from_int(self, value, source, signed_, width):
        if signed_:
            return self.from_signed(sext(value, source, 64), width)
        return self.from_unsigned(zext(value, source, 64), width)

    def resize(self, value, source, target):
        if source == target:
            return value
        if source == 32:
            name = self.function("fp_ext", [sort(32)], sort(64))
        else:
            name = self.function("fp_narrow", [sort(64)], sort(32))
        return self.bind(f"({name} {value})", target)


def nonnegative(value):
    shape = E.SHAPES.get(value)
    if shape is not None and shape[0] == "zext" and shape[2] < 64:
        return True
    number = E.num(value)
    return number is not None and number < sign(64)


def theory(query):
    found = getattr(query, "floats", None)
    if found is None:
        found = Floats(query)
        query.floats = found
    return found


def ucomis_flags(floats, a, b, width):
    unordered = floats.unordered(a, b, width)
    return {
        "ZF": or_(floats.equal(a, b, width), unordered),
        "PF": unordered,
        "CF": or_(floats.less(a, b, width), unordered),
        "SF": "false",
        "OF": "false",
    }


def fcmp_flags(floats, a, b, width):
    less = floats.less(a, b, width)
    return {
        "N": less,
        "Z": floats.equal(a, b, width),
        "C": not_(less),
        "V": floats.unordered(a, b, width),
    }

