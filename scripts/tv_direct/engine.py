import re
from dataclasses import dataclass

from .ssa import tv

Unsupported = tv.Unsupported
bits = tv.bits
and_ = tv.and_
or_ = tv.or_
not_ = tv.not_
ite = tv.ite
eq_ = tv.eq_

CONST = re.compile(r"^\(_ bv(\d+) (\d+)\)$")
BYTE_ARRAY = "(Array (_ BitVec 64) (_ BitVec 8))"
TAG_STACK = 0x01
TAG_IMAGE = 0x40
INSTRUCTION_BUDGET = 40000


def num(term):
    match = CONST.match(term)
    return int(match.group(1)) if match else None


def mask(width):
    return (1 << width) - 1


def signed(value, width):
    value &= mask(width)
    return value - (1 << width) if value >> (width - 1) else value


def fold(op, x, y, width):
    if op == "bvadd":
        return bits(x + y, width)
    if op == "bvsub":
        return bits(x - y, width)
    if op == "bvmul":
        return bits(x * y, width)
    if op == "bvand":
        return bits(x & y, width)
    if op == "bvor":
        return bits(x | y, width)
    if op == "bvxor":
        return bits(x ^ y, width)
    if op == "bvshl":
        return bits(x << y if y < width else 0, width)
    if op == "bvlshr":
        return bits(x >> y if y < width else 0, width)
    if op == "bvashr":
        return bits(signed(x, width) >> min(y, width), width)
    if op == "bvudiv":
        return bits(x // y if y else mask(width), width)
    if op == "bvurem":
        return bits(x % y if y else x, width)
    if op == "=":
        return "true" if x == y else "false"
    if op == "bvult":
        return "true" if x < y else "false"
    if op == "bvule":
        return "true" if x <= y else "false"
    if op == "bvugt":
        return "true" if x > y else "false"
    if op == "bvuge":
        return "true" if x >= y else "false"
    if op == "bvsgt":
        return "true" if signed(x, width) > signed(y, width) else "false"
    if op == "bvsge":
        return "true" if signed(x, width) >= signed(y, width) else "false"
    if op == "bvslt":
        return "true" if signed(x, width) < signed(y, width) else "false"
    if op == "bvsle":
        return "true" if signed(x, width) <= signed(y, width) else "false"
    return None


def op2(op, a, b, width):
    x = num(a)
    y = num(b)
    if x is not None and y is not None:
        found = fold(op, x, y, width)
        if found is not None:
            return found
    if y == 0 and op in ("bvadd", "bvsub", "bvor", "bvxor", "bvshl", "bvlshr", "bvashr"):
        return a
    if x == 0 and op in ("bvadd", "bvor", "bvxor"):
        return b
    if op in ("bvand", "bvmul") and (x == 0 or y == 0):
        return bits(0, width)
    if op == "bvand" and y == mask(width):
        return a
    if op == "bvand" and x == mask(width):
        return b
    if op == "bvmul" and y == 1:
        return a
    if op == "bvmul" and x == 1:
        return b
    if op == "=" and a == b:
        return "true"
    if op == "bvsub":
        found = SHAPES.get(a)
        if found is not None and found[0] == "add":
            if found[2] == b:
                return found[1]
            if found[1] == b:
                return found[2]
    if op == "bvlshr" and y is not None and 0 < y < width:
        found = SHAPES.get(a)
        if found is not None and found[0] == "shl" and found[2] == y:
            return zext(extract(width - 1 - y, 0, found[1]), width - y, width)
    result = f"({op} {a} {b})"
    if op == "bvadd" and width == 64:
        SHAPES[result] = ("add", a, b, 0)
    if op == "bvshl" and y is not None and 0 < y < width:
        SHAPES[result] = ("shl", a, y, 0)
    return result


SHAPES = {}
BOUNDED = set()
BOUNDED_STEP = 1 << 20
BOUNDED_LIMIT = 1 << 41
COMPARES = {}


def linear(term):
    value = num(term)
    if value is not None:
        return value, []
    shape = SHAPES.get(term)
    if shape is not None and shape[0] == "add":
        a_const, a_terms = linear(shape[1])
        b_const, b_terms = linear(shape[2])
        return (a_const + b_const) % (1 << 64), a_terms + b_terms
    return 0, [term]


def bounded_tag(address):
    constant, terms = linear(address)
    if not terms:
        return None
    reach = constant & ((1 << 56) - 1)
    for term in terms:
        shape = SHAPES.get(term)
        if term in BOUNDED:
            reach += BOUNDED_LIMIT
        elif shape is not None and shape[0] == "shl" and shape[1] in BOUNDED:
            reach += BOUNDED_LIMIT << shape[2]
        else:
            return None
    if reach >= 1 << 56:
        return None
    return constant >> 56


def record_compare(flags, left, right, width):
    COMPARES[flags] = (left, right, width)


def compared(flags, kind):
    found = COMPARES.get(flags)
    if found is None:
        return None
    left, right, width = found
    if kind == "eq":
        return op2("=", left, right, width)
    return op2(f"bv{kind}", left, right, width)


def extract(hi, lo, term, width=None):
    if width is not None and hi == width - 1 and lo == 0:
        return term
    value = num(term)
    if value is not None:
        return bits(value >> lo, hi - lo + 1)
    shape = SHAPES.get(term)
    if shape is not None:
        kind, inner, size, offset = shape
        if kind == "extract" and hi == size - 1 and lo == 0:
            return term
        if kind in ("zext", "sext") and hi < size:
            return extract(hi, lo, inner, size)
        if kind in ("zext", "sext") and lo == 0:
            return (zext if kind == "zext" else sext)(inner, size, hi + 1)
        if kind == "extract":
            return extract(hi + offset, lo + offset, inner)
    result = f"((_ extract {hi} {lo}) {term})"
    SHAPES[result] = ("extract", term, hi - lo + 1, lo)
    return result


def zext(term, src, dst):
    if dst == src:
        return term
    value = num(term)
    if value is not None:
        return bits(value, dst)
    result = f"((_ zero_extend {dst - src}) {term})"
    SHAPES[result] = ("zext", term, src, 0)
    return result


def sext(term, src, dst):
    if dst == src:
        return term
    value = num(term)
    if value is not None:
        return bits(signed(value, src), dst)
    result = f"((_ sign_extend {dst - src}) {term})"
    SHAPES[result] = ("sext", term, src, 0)
    return result


def concat(*parts):
    if len(parts) == 1:
        return parts[0]
    merged = [parts[0]]
    for part in parts[1:]:
        left = SHAPES.get(merged[-1])
        right = SHAPES.get(part)
        if left and right and left[0] == right[0] == "extract" and left[1] == right[1] and \
                right[3] + right[2] == left[3]:
            merged[-1] = extract(left[3] + left[2] - 1, right[3], left[1])
        else:
            merged.append(part)
    parts = merged
    if len(parts) == 1:
        return parts[0]
    constants = [CONST.match(part) for part in parts]
    if all(constants):
        value = 0
        width = 0
        for match in constants:
            value = (value << int(match.group(2))) | int(match.group(1))
            width += int(match.group(2))
        return bits(value, width)
    return f"(concat {' '.join(parts)})"


def bnot(term, width):
    value = num(term)
    if value is not None:
        return bits(~value, width)
    return f"(bvnot {term})"


def neg(term, width):
    value = num(term)
    if value is not None:
        return bits(-value, width)
    return f"(bvneg {term})"


def bool_bv(cond, width=64):
    return ite(cond, bits(1, width), bits(0, width))


def bit(term, index):
    return f"(= ((_ extract {index} {index}) {term}) #b1)"


def msb(term, width):
    value = num(term)
    if value is not None:
        return "true" if value >> (width - 1) & 1 else "false"
    return bit(term, width - 1)


def is_zero(term, width):
    return op2("=", term, bits(0, width), width)


def parity(term):
    value = num(term)
    if value is not None:
        return "true" if bin(value & 0xff).count("1") % 2 == 0 else "false"
    parts = " ".join(f"((_ extract {i} {i}) {term})" for i in range(8))
    return f"(= (bvxor {parts}) #b0)"


def popcount(term, width):
    terms = [f"((_ zero_extend {width - 1}) ((_ extract {bit} {bit}) {term}))" for bit in range(width)]
    return f"(bvadd {' '.join(terms)})" if len(terms) > 1 else terms[0]


def count_trailing(term, width):
    result = bits(width, width)
    for index in reversed(range(width)):
        result = f"(ite (= ((_ extract {index} {index}) {term}) #b1) {bits(index, width)} {result})"
    return result


def count_leading(term, width):
    result = bits(width, width)
    for index in range(width):
        result = f"(ite (= ((_ extract {index} {index}) {term}) #b1) {bits(width - 1 - index, width)} {result})"
    return result


def reverse_bytes(term, width):
    return concat(*[extract(8 * i + 7, 8 * i, term) for i in range(width // 8)])


def reverse_bits(term, width):
    return concat(*[extract(i, i, term) for i in range(width)])


def rotate_right(term, amount, width):
    amount = op2("bvurem", amount, bits(width, width), width)
    left = op2("bvshl", term, op2("bvsub", bits(width, width), amount, width), width)
    right = op2("bvlshr", term, amount, width)
    return ite(op2("=", amount, bits(0, width), width), term, op2("bvor", left, right, width))


class Ctx:
    def __init__(self, query):
        self.query = query
        self.prov = {}
        self.bounds = {}
        self.counter = 0
        self.budget = INSTRUCTION_BUDGET

    def bind(self, expr, sort="(_ BitVec 64)"):
        name = self.query.bind(expr, sort)
        if name != expr:
            tag = self.prov.get(expr)
            if tag is not None:
                self.prov[name] = tag
            shape = SHAPES.get(expr)
            if shape is not None:
                SHAPES[name] = shape
        return name

    def fresh(self, sort, prefix="h"):
        self.counter += 1
        return self.query.declare(f"{prefix}{self.counter}_{len(self.query.lines)}", sort)

    def tag(self, term, tag):
        self.prov[term] = tag
        return term

    def add(self, a, b, width=64):
        result = op2("bvadd", a, b, width)
        if width == 64:
            ta = self.prov.get(a)
            tb = self.prov.get(b)
            if ta is not None and tb is None:
                self.prov[result] = ta
            elif tb is not None and ta is None:
                self.prov[result] = tb
        return result

    def sub(self, a, b, width=64):
        result = op2("bvsub", a, b, width)
        if width == 64 and a in self.prov and b not in self.prov:
            self.prov[result] = self.prov[a]
        return result

    def tick(self):
        self.budget -= 1
        if self.budget < 0:
            raise Unsupported("too_large", "the lifted body exceeds the encoding budget")


class Init:
    def byte(self, ctx, address):
        raise NotImplementedError

    def array(self, ctx):
        raise NotImplementedError


class FreshInit(Init):
    def __init__(self, label):
        self.label = label
        self.term = None

    def array(self, ctx):
        if self.term is None:
            self.term = ctx.fresh(BYTE_ARRAY, self.label)
        return self.term

    def byte(self, ctx, address):
        return f"(select {self.array(ctx)} {bits(address, 64)})"


class BytesInit(Init):
    def __init__(self, content, fallback=None):
        self.content = content
        self.fallback = fallback
        self.term = None

    def byte(self, ctx, address):
        found = self.content.get(address)
        if found is not None:
            return found if isinstance(found, str) else bits(found, 8)
        if self.fallback is not None:
            return self.fallback.byte(ctx, address)
        return bits(0, 8)

    def array(self, ctx):
        if self.term is None:
            base = self.fallback.array(ctx) if self.fallback is not None else \
                f"((as const {BYTE_ARRAY}) #x00)"
            for address, value in sorted(self.content.items()):
                term = value if isinstance(value, str) else bits(value, 8)
                base = f"(store {base} {bits(address, 64)} {term})"
            self.term = ctx.bind(base, BYTE_ARRAY)
        return self.term


class ElementInit(Init):
    def __init__(self, base, size, arrays, sort_width):
        self.base = base
        self.size = size
        self.shift = size.bit_length() - 1
        self.arrays = arrays
        self.width = sort_width
        self.term = None

    def element(self, index_term):
        return f"(select {self.arrays} {index_term})"

    def byte(self, ctx, address):
        offset = (address - self.base) % (1 << 64)
        word = self.element(bits(offset >> self.shift, 64))
        low = (offset & (self.size - 1)) * 8
        return extract(low + 7, low, word)

    def array(self, ctx):
        if self.term is None:
            offset = f"(bvsub a {bits(self.base, 64)})"
            index = f"(bvlshr {offset} {bits(self.shift, 64)})"
            word = self.element(index)
            if self.size == 1:
                body = word
            else:
                low = f"(bvshl (bvand {offset} {bits(self.size - 1, 64)}) {bits(3, 64)})"
                body = f"((_ extract 7 0) (bvlshr {word} ((_ extract {self.width - 1} 0) {low})))"
                if self.width < 64:
                    low_narrow = f"((_ extract {self.width - 1} 0) {low})"
                    body = f"((_ extract 7 0) (bvlshr {word} {low_narrow}))"
            self.term = ctx.bind(f"(lambda ((a (_ BitVec 64))) {body})", BYTE_ARRAY)
        return self.term


class Region:
    __slots__ = ("tag", "init", "cells", "array", "writable", "touched", "elements")

    def __init__(self, tag, init, writable=True, cells=None, array=None, touched=False, elements=None):
        self.tag = tag
        self.init = init
        self.cells = cells if cells is not None else {}
        self.array = array
        self.writable = writable
        self.touched = touched
        if elements is None and array is None and not self.cells and isinstance(init, ElementInit):
            elements = init.arrays
        self.elements = elements

    def clone(self, cells=None, array=None, elements=None):
        if elements is not None:
            return Region(self.tag, self.init, self.writable, None, None, True, elements)
        if cells is not None or array is not None:
            region = Region(self.tag, self.init, self.writable, cells, array, True, None)
            region.elements = None
            return region
        return Region(self.tag, self.init, self.writable, self.cells, None, True, self.elements)

    def element_view(self):
        init = self.init
        if self.elements is init.arrays:
            return init
        return ElementInit(init.base, init.size, self.elements, init.width)

    def read(self, ctx, address):
        if self.elements is not None:
            return self.element_view().byte(ctx, address)
        if self.array is not None:
            return f"(select {self.array} {bits(address, 64)})"
        found = self.cells.get(address)
        return found if found is not None else self.init.byte(ctx, address)

    def as_array(self, ctx):
        if self.array is not None:
            return self.array
        if self.elements is not None:
            return self.element_view().array(ctx)
        term = self.init.array(ctx)
        for address, value in sorted(self.cells.items()):
            term = f"(store {term} {bits(address, 64)} {value})"
        return ctx.bind(term, BYTE_ARRAY)


class State:
    __slots__ = ("regs", "flags", "mem", "extra")

    def __init__(self, regs, flags, mem, extra=None):
        self.regs = regs
        self.flags = flags
        self.mem = mem
        self.extra = extra if extra is not None else {}

    def copy(self):
        return State(dict(self.regs), dict(self.flags), dict(self.mem), dict(self.extra))


def tag_of(address):
    return address >> 56


class Memory:
    def __init__(self, ctx, bounds=None):
        self.ctx = ctx
        self.bounds = bounds or {}

    def in_bounds(self, tag, address, size):
        bound = self.bounds.get(tag)
        if bound is None:
            return "true"
        base, length = bound
        if size > length:
            return "false"
        value = num(address)
        if value is not None:
            return "true" if 0 <= value - base <= length - size else "false"
        offset = op2("bvsub", address, bits(base, 64), 64)
        return f"(bvule {offset} {bits(length - size, 64)})"

    def element_index(self, region, address):
        init = region.init
        constant, terms = linear(address)
        if len(terms) == 1:
            shape = SHAPES.get(terms[0])
            rest = (constant - init.base) % (1 << 64)
            if init.shift == 0:
                return op2("bvadd", terms[0], bits(rest, 64), 64), "true"
            if shape is not None and shape[0] == "shl" and shape[2] == init.shift and rest % init.size == 0:
                index = op2("bvadd", shape[1], bits(rest >> init.shift, 64), 64)
                if init.shift and not (shape[1] in BOUNDED and rest >> init.shift < BOUNDED_STEP):
                    index = op2("bvand", index, bits((1 << (64 - init.shift)) - 1, 64), 64)
                return index, "true"
        offset = op2("bvsub", address, bits(init.base, 64), 64)
        aligned = op2("=", op2("bvand", offset, bits(init.size - 1, 64), 64), bits(0, 64), 64)
        return op2("bvlshr", offset, bits(init.shift, 64), 64), aligned

    def load(self, state, address, size):
        ctx = self.ctx
        value = num(address)
        if value is not None:
            region = state.mem.get(tag_of(value))
            if region is None or self.in_bounds(region.tag, address, size) == "false":
                return bits(0, 8 * size), "true"
            if region.elements is not None and size == region.init.size:
                index, aligned = self.element_index(region, address)
                if aligned == "true":
                    return f"(select {region.elements} {index})", "false"
            parts = [region.read(ctx, (value + i) % (1 << 64)) for i in range(size)]
            return concat(*reversed(parts)), "false"
        address = ctx.bind(address)
        candidates = self.candidates(state, address, False)
        if not candidates:
            return bits(0, 8 * size), "true"
        result = bits(0, 8 * size)
        inside = []
        faults = []
        for region in candidates:
            hit = and_(self.within(address, region.tag), self.in_bounds(region.tag, address, size))
            inside.append(hit)
            if region.elements is not None and size % region.init.size == 0:
                index, aligned = self.element_index(region, address)
                index = ctx.bind(index)
                faults.append(and_(hit, not_(aligned)))
                words = [f"(select {region.elements} {index if j == 0 else op2('bvadd', index, bits(j, 64), 64)})"
                         for j in range(size // region.init.size)]
                result = ite(hit, concat(*reversed(words)), result)
                continue
            array = region.as_array(ctx)
            if array is not region.array:
                state.mem[region.tag] = region.clone(array=array)
            parts = []
            for i in range(size):
                at = address if i == 0 else f"(bvadd {address} {bits(i, 64)})"
                parts.append(f"(select {array} {at})")
            result = ite(hit, concat(*reversed(parts)), result)
        return result, or_(not_(or_(*inside)), *faults)

    def store(self, state, address, data, size):
        ctx = self.ctx
        value = num(address)
        parts = [extract(8 * i + 7, 8 * i, data) for i in range(size)]
        if value is not None:
            region = state.mem.get(tag_of(value))
            if region is None or not region.writable or self.in_bounds(region.tag, address, size) == "false":
                return "true"
            if region.elements is not None and size == region.init.size:
                index, aligned = self.element_index(region, address)
                if aligned == "true":
                    updated = ctx.bind(f"(store {region.elements} {index} {data})", self.element_sort(region))
                    state.mem[region.tag] = region.clone(elements=updated)
                    return "false"
            if region.elements is not None:
                region = region.clone(array=region.as_array(ctx))
            if region.array is not None:
                array = region.array
                for i, part in enumerate(parts):
                    array = f"(store {array} {bits((value + i) % (1 << 64), 64)} {part})"
                state.mem[region.tag] = region.clone(array=ctx.bind(array, BYTE_ARRAY))
                return "false"
            cells = dict(region.cells)
            for i, part in enumerate(parts):
                cells[(value + i) % (1 << 64)] = part
            state.mem[region.tag] = region.clone(cells=cells)
            return "false"
        address = ctx.bind(address)
        candidates = self.candidates(state, address, True)
        inside = []
        faults = []
        for region in candidates:
            hit = and_(self.within(address, region.tag), self.in_bounds(region.tag, address, size))
            inside.append(hit)
            if region.elements is not None and size % region.init.size == 0:
                index, aligned = self.element_index(region, address)
                faults.append(and_(hit, not_(aligned)))
                index = ctx.bind(index)
                width = region.init.width
                updated = region.elements
                for j in range(size // region.init.size):
                    at = index if j == 0 else op2("bvadd", index, bits(j, 64), 64)
                    updated = f"(store {updated} {at} {extract(width * j + width - 1, width * j, data)})"
                updated = ite(hit, updated, region.elements)
                state.mem[region.tag] = region.clone(elements=ctx.bind(updated, self.element_sort(region)))
                continue
            array = region.as_array(ctx)
            updated = array
            for i, part in enumerate(parts):
                at = address if i == 0 else f"(bvadd {address} {bits(i, 64)})"
                updated = f"(store {updated} {at} {part})"
            state.mem[region.tag] = region.clone(array=ctx.bind(ite(hit, updated, array), BYTE_ARRAY))
        return or_(not_(or_(*inside)), *faults)

    def element_sort(self, region):
        return f"(Array (_ BitVec 64) (_ BitVec {region.init.width}))"

    def within(self, address, tag):
        if bounded_tag(address) == tag:
            return "true"
        return f"(= ((_ extract 63 56) {address}) {bits(tag, 8)})"

    def candidates(self, state, address, writing):
        tag = self.ctx.prov.get(address)
        if tag is None:
            tag = bounded_tag(address)
        if tag is not None:
            region = state.mem.get(tag)
            if region is None or (writing and not region.writable):
                return []
            return [region]
        return [region for region in state.mem.values() if region.writable or not writing]


class Lifted:
    def __init__(self, name, entry, blocks, succs):
        self.name = name
        self.entry = entry
        self.blocks = blocks
        self.succs = succs
        self.analysis = None

    def analyze(self):
        if self.analysis is not None:
            return self.analysis
        order = []
        back = set()
        state = {self.entry: 1}
        stack = [(self.entry, iter(self.succs.get(self.entry, ())))]
        while stack:
            key, children = stack[-1]
            advanced = False
            for child in children:
                if state.get(child) == 1:
                    back.add((key, child))
                elif child not in state:
                    state[child] = 1
                    stack.append((child, iter(self.succs.get(child, ()))))
                    advanced = True
                    break
            if not advanced:
                state[key] = 2
                order.append(key)
                stack.pop()
        order.reverse()
        self.analysis = (order, back)
        return self.analysis

    def loops(self):
        _, back = self.analyze()
        preds = {}
        for key, targets in self.succs.items():
            for target in targets:
                preds.setdefault(target, set()).add(key)
        found = {}
        for tail, header in back:
            body = found.setdefault(header, {header})
            work = [tail]
            while work:
                key = work.pop()
                if key in body:
                    continue
                body.add(key)
                work.extend(preds.get(key, ()))
        return found


@dataclass
class Path:
    alive: str


@dataclass
class Outcome:
    returned: str
    state: object
    trap: str
    stuck: str


class Machine:
    def __init__(self, ctx, lifter, bound):
        self.ctx = ctx
        self.lifter = lifter
        self.bound = bound
        self.mem = Memory(ctx, ctx.bounds)
        self.bad = []
        self.cyclic = False
        self.depth = 0
        self.returns_to = []
        self.guard = None
        self.guarded = {}

    def trap(self, path, cond):
        if cond == "false":
            return
        hit = self.ctx.bind(and_(path.alive, cond), "Bool")
        self.traps.append(hit)
        path.alive = self.ctx.bind(and_(path.alive, not_(cond)), "Bool")

    def violate(self, path, cond):
        if cond == "false":
            return
        self.bad.append(self.ctx.bind(and_(path.alive, cond), "Bool"))

    def merge(self, incoming):
        if len(incoming) == 1:
            return incoming[0][1].copy()
        ctx = self.ctx
        states = [item[1] for item in incoming]
        conds = [item[0] for item in incoming]
        regs = {}
        for name in [k for k in states[0].regs if all(k in s.regs for s in states[1:])]:
            values = [s.regs[name] for s in states]
            regs[name] = self.join(conds, values, self.lifter.sort(name))
        flags = {}
        for name in [k for k in states[0].flags if all(k in s.flags for s in states[1:])]:
            values = [s.flags[name] for s in states]
            flags[name] = self.join(conds, values, "Bool")
        mem = {}
        for tag in [k for k in states[0].mem if all(k in s.mem for s in states[1:])]:
            regions = [s.mem[tag] for s in states]
            if all(r is regions[0] for r in regions):
                mem[tag] = regions[0]
                continue
            first = regions[0]
            if all(r.elements is not None for r in regions):
                sort = f"(Array (_ BitVec 64) (_ BitVec {first.init.width}))"
                mem[tag] = Region(tag, first.init, first.writable, None, None, True,
                                  self.join(conds, [r.elements for r in regions], sort))
                continue
            if all(r.array is None and r.elements is None for r in regions):
                addresses = set()
                for r in regions:
                    addresses.update(r.cells)
                cells = {}
                for address in addresses:
                    values = [r.read(ctx, address) for r in regions]
                    cells[address] = self.join(conds, values, "(_ BitVec 8)")
                merged = Region(tag, first.init, first.writable, cells, None, True)
                merged.elements = None
                mem[tag] = merged
            else:
                arrays = [r.as_array(ctx) for r in regions]
                merged = Region(tag, first.init, first.writable, {}, self.join(conds, arrays, BYTE_ARRAY), True)
                merged.elements = None
                mem[tag] = merged
        extra = {}
        for key, value in states[0].extra.items():
            if all(s.extra.get(key) == value for s in states[1:]):
                extra[key] = value
        return State(regs, flags, mem, extra)

    def join(self, conds, values, sort):
        if all(v == values[0] for v in values):
            return values[0]
        result = values[-1]
        for cond, value in zip(reversed(conds[:-1]), reversed(values[:-1])):
            result = ite(cond, value, result)
        tags = {self.ctx.prov.get(v) for v in values}
        bound = self.ctx.bind(result, sort)
        if len(tags) == 1 and None not in tags:
            self.ctx.prov[bound] = tags.pop()
        return bound

    def run(self, program, state, cond="true", start=None, stops=()):
        order, back = program.analyze()
        if back:
            self.cyclic = True
        saved_traps = getattr(self, "traps", None)
        self.traps = []
        arrivals = []
        pending = {(program.entry if start is None else start, 0): [(cond, state)]}
        stuck = []
        returns = []
        for level in range(self.bound + 1):
            for key in order:
                incoming = pending.pop((key, level), None)
                if not incoming:
                    continue
                reach = self.ctx.bind(or_(*[edge[0] for edge in incoming]), "Bool")
                if reach == "false":
                    continue
                current = self.merge(incoming)
                path = Path(reach)
                edges = self.lifter.execute(self, program, key, current, path)
                for edge in edges:
                    kind = edge[0]
                    if edge[1] == "false":
                        continue
                    if kind == "ret":
                        returns.append((edge[1], edge[2]))
                    elif kind == "stuck":
                        stuck.append(edge[1])
                    elif kind == "goto":
                        target = edge[2]
                        if target in stops:
                            arrivals.append((target, edge[1], edge[3]))
                            continue
                        if self.guard is not None and target in self.guarded.get(id(program), ()) and \
                                not self.guard(edge[1]):
                            continue
                        next_level = level + (1 if (key, target) in back else 0)
                        if next_level > self.bound:
                            stuck.append(edge[1])
                            continue
                        pending.setdefault((target, next_level), []).append((edge[1], edge[3]))
                    elif kind == "tail":
                        _, alive, callee, entry_state = edge
                        self.depth += 1
                        if self.depth > 8:
                            raise Unsupported("too_large", "calls nest too deeply")
                        inner_traps = self.traps
                        outcome = self.run(callee, entry_state, alive)
                        self.traps = inner_traps
                        self.traps.append(outcome.trap)
                        stuck.append(outcome.stuck)
                        self.depth -= 1
                        if outcome.returned != "false":
                            returns.append((outcome.returned, outcome.state))
                    elif kind == "call":
                        _, alive, callee, target, entry_state, marker = edge
                        self.depth += 1
                        if self.depth > 8:
                            raise Unsupported("too_large", "calls nest too deeply")
                        self.returns_to.append(marker)
                        inner_traps = self.traps
                        outcome = self.run(callee, entry_state, alive)
                        self.traps = inner_traps
                        self.traps.append(outcome.trap)
                        stuck.append(outcome.stuck)
                        self.returns_to.pop()
                        self.depth -= 1
                        if outcome.returned == "false":
                            continue
                        after = self.lifter.after_call(self, outcome.state, edge)
                        next_level = level + (1 if (key, target) in back else 0)
                        if next_level > self.bound:
                            stuck.append(outcome.returned)
                            continue
                        pending.setdefault((target, next_level), []).append((outcome.returned, after))
        for leftover in pending.values():
            for edge in leftover:
                stuck.append(edge[0])
        returned = self.ctx.bind(or_(*[item[0] for item in returns]), "Bool")
        merged = self.merge(returns) if returns else None
        trap = self.ctx.bind(or_(*self.traps), "Bool")
        self.traps = saved_traps if saved_traps is not None else []
        if stops:
            self.arrivals = arrivals
        return Outcome(returned, merged, trap, self.ctx.bind(or_(*stuck), "Bool"))
