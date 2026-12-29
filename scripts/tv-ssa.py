#!/usr/bin/env python3

import argparse
import os
from dataclasses import dataclass, field
from pathlib import Path
import re
import resource
import shutil
import struct
import subprocess
import sys
import time

DESCRIPTION = (
    "Prove with Z3 that the functions `kizu ir --opt` and `kizu ir --opt=size` print behave like the "
    "unoptimized IR: the same traps, return values, writes through references and slices, and halting, "
    "for every input the parameter types admit."
)
ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "scripts/tv-ssa"
CI_SOURCES = [CORPUS / "cases.kizu", CORPUS / "std.kizu", CORPUS / "slp.kizu"]
LEVELS = ["opt", "opt=size"]
CI_FLOOR = 546
INTEGERS = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True), "i64": (64, True), "isize": (64, True),
    "u8": (8, False), "u16": (16, False), "u32": (32, False), "u64": (64, False), "usize": (64, False),
}
VECTOR = re.compile(r"^([iuf])(\d+)x(\d+)$")
FIXED = re.compile(r"^\[(\d+)\](.+)$")
NUMBER = re.compile(r"^-?(0x[0-9a-fA-F_]+|[0-9_]+)$")
ARITHMETIC = {"+": "bvadd", "-": "bvsub", "*": "bvmul"}
FLOAT_ARITHMETIC = {"+": "add", "-": "sub", "*": "mul", "/": "div"}
BITWISE = {"&": "bvand", "|": "bvor", "^": "bvxor"}
SIGNED_COMPARE = {"<": "bvslt", "<=": "bvsle", ">": "bvsgt", ">=": "bvsge"}
UNSIGNED_COMPARE = {"<": "bvult", "<=": "bvule", ">": "bvugt", ">=": "bvuge"}
LIMIT_LEN = 1 << 40
Z3_MEMORY_MB = 1024
Z3_MEMORY_CEILING_MB = 1536
Z3_RECYCLE = 256
QUERY_BYTES = 2 << 20
INLINE_BUDGET = 60000
FLOAT_OPS = ("float.",)
ATOMIC_OPS = ("atomic.",)
SYSTEM_OPS = ("volatile.", "aarch64.", "gpu.")
CONTAINER_OPS = ("array.", "map.", "box.", "arena.", "table.")
IO_OPS = ("print.", "test.")


class Unsupported(Exception):
    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class QueryBudgetExceeded(Unsupported):
    def __init__(self, size):
        super().__init__("query_budget", f"the SMT query grows past {QUERY_BYTES} bytes ({size})")


def split_top(text):
    parts = []
    depth = 0
    start = 0
    quote = False
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == '"':
                quote = False
        elif char == '"':
            quote = True
        elif char in "<([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ">" and (index == 0 or text[index - 1] != "-"):
            depth -= 1
        elif char == "," and depth == 0 and text[index + 1:index + 2] == " ":
            parts.append(text[start:index])
            start = index + 2
            index += 2
            continue
        index += 1
    tail = text[start:]
    if tail.strip() or parts:
        parts.append(tail)
    return parts


def head_token(text):
    depth = 0
    for index, char in enumerate(text):
        if char in "<([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ">" and (index == 0 or text[index - 1] != "-"):
            depth -= 1
        elif char == " " and depth == 0:
            return text[:index], text[index + 1:]
    return text, ""


def find_top(text, needle):
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if depth == 0 and text.startswith(needle, index):
            return index
        if char in "<([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ">" and (index == 0 or text[index - 1] != "-"):
            depth -= 1
        index += 1
    return -1


def split_value(text):
    name, _, type_name = text.strip().partition(": ")
    return name.strip(), type_name.strip()


def literal(text):
    text = text.replace("_", "")
    negative = text.startswith("-")
    digits = text[1:] if negative else text
    value = int(digits, 16) if digits.startswith(("0x", "0X")) else int(digits)
    return -value if negative else value


@dataclass
class Instr:
    result: tuple
    op: str
    args: list
    detail: object = None
    extern: bool = False


@dataclass
class Block:
    label: str
    instrs: list
    terminator: tuple = None


@dataclass
class Function:
    name: str
    params: list
    ret: str
    blocks: list
    lines: tuple = (0, 0)


@dataclass
class Module:
    functions: dict = field(default_factory=dict)
    constrained: dict = field(default_factory=dict)
    structs: dict = field(default_factory=dict)
    unions: dict = field(default_factory=dict)
    enums: dict = field(default_factory=dict)
    errors: set = field(default_factory=set)
    combined: dict = field(default_factory=dict)


def parse_instr(line):
    result = None
    body = line
    if line.startswith("%"):
        at = find_top(line, " = ")
        if at > 0:
            result = split_value(line[:at])
            body = line[at + 3:]
    extern = False
    if body.startswith("extern "):
        extern = True
        body = body[len("extern "):]
        _, body = head_token(body)
    if body.startswith("call.") or body.startswith("func.addr."):
        op, rest = head_token(body)
    else:
        op, _, rest = body.partition(" ")
    rest = rest.strip()
    if op == "const":
        return Instr(result, op, [], rest, extern)
    if op == "phi":
        incoming = []
        for part in split_top(rest):
            inner = part.strip()[1:-1]
            label, value = split_top(inner)
            incoming.append((label.strip(), split_value(value)))
        return Instr(result, op, [], incoming, extern)
    if op == "struct.new":
        fields = []
        inner = rest.strip()[1:-1]
        for part in split_top(inner):
            name, _, value = part.partition(": ")
            fields.append((name.strip(), split_value(value)))
        return Instr(result, op, [], fields, extern)
    if op == "cond_fail":
        parts = split_top(rest)
        return Instr(result, op, [split_value(parts[0])], ", ".join(parts[1:]), extern)
    if op == "cast":
        parts = split_top(rest)
        target = parts[1].strip() if len(parts) > 1 else result[1]
        return Instr(result, op, [split_value(parts[0])], target, extern)
    cleanup = None
    if rest.startswith("cleanup "):
        cleanup = rest
        rest = ""
    else:
        cleanup_at = find_top(rest, ", cleanup ")
        if cleanup_at >= 0:
            cleanup = rest[cleanup_at + 2:].strip()
            rest = rest[:cleanup_at].strip()
    args = []
    immediates = []
    for part in split_top(rest):
        if ": " in part and not part.startswith('"'):
            args.append(split_value(part))
        else:
            immediates.append(part.strip())
    if cleanup is not None:
        immediates.append(cleanup)
    return Instr(result, op, args, immediates, extern)


def parse_terminator(line):
    op, _, rest = line.partition(" ")
    if op == "jump":
        return ("jump", rest.strip())
    if op == "branch":
        parts = split_top(rest)
        return ("branch", split_value(parts[0]), parts[1].strip(), parts[2].strip())
    if op == "return":
        return ("return", split_value(rest))
    if line == "unreachable":
        return ("unreachable",)
    return None


def parse_where(clause):
    ranges = []
    for part in clause.split(" or "):
        low, _, high = part.partition("..=")
        ranges.append((literal(low.strip()), literal(high.strip())))
    return ranges


def header_body(text, keyword):
    rest = text[len(keyword):]
    at = find_top(rest, " {")
    name = rest[:at].strip()
    inner = rest[at + 2:].rstrip()
    if inner.endswith("}"):
        inner = inner[:-1]
    return name, [part.strip() for part in split_top(inner.strip()) if part.strip()]


def parse_header(module, line):
    if line.startswith("type "):
        rest = line[len("type "):]
        name, _, definition = rest.partition(" = ")
        base, _, clause = definition.partition(" where ")
        module.constrained[name.strip()] = (base.strip(), parse_where(clause) if clause else None)
        return True
    if line.startswith("struct "):
        name, parts = header_body(line, "struct ")
        module.structs[name] = [split_value(part) for part in parts]
        return True
    if line.startswith("union "):
        name, parts = header_body(line, "union ")
        variants = []
        for part in parts:
            variant, _, payload = part.partition(": ")
            variants.append((variant.strip(), payload.strip() or None))
        module.unions[name] = variants
        return True
    if line.startswith("error ") and " = " in line and not line.endswith("}"):
        name, _, origins = line[len("error "):].partition(" = ")
        module.combined[name.strip()] = [origin.strip() for origin in origins.split(" or ")]
        return True
    for keyword in ("enum ", "error "):
        if line.startswith(keyword):
            name, parts = header_body(line, keyword)
            tags = {}
            for part in parts:
                tag, _, value = part.partition(" = ")
                tags[tag.strip()] = literal(value.strip())
            module.enums[name] = tags
            if keyword == "error ":
                module.errors.add(name)
            return True
    return False


def parse_function_header(line):
    text = line[:-1].rstrip()
    if text.startswith("export "):
        text = text[len("export "):]
        _, text = head_token(text)
    text = text[len("fn "):]
    depth = 0
    open_at = -1
    for index, char in enumerate(text):
        if char == "<":
            depth += 1
        elif char == ">" and text[index - 1] != "-":
            depth -= 1
        elif char == "(" and depth == 0:
            open_at = index
            break
    depth = 0
    close_at = -1
    for index in range(open_at, len(text)):
        char = text[index]
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
            if depth == 0:
                close_at = index
                break
    name = text[:open_at]
    params = [split_value(part) for part in split_top(text[open_at + 1:close_at])]
    ret = text[close_at + 1:].strip()
    if ret.startswith("->"):
        ret = ret[2:].strip()
    return name, params, ret


def parse_module(text):
    module = Module()
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if parse_header(module, line):
            continue
        if not (line.startswith("fn ") or line.startswith("export ")) or not line.endswith("{"):
            continue
        start = index - 1
        name, params, ret = parse_function_header(line)
        blocks = []
        while index < len(lines) and lines[index] != "}":
            row = lines[index]
            index += 1
            if not row.startswith("  "):
                blocks.append(Block(row.rstrip(":"), []))
                continue
            row = row.strip()
            terminator = parse_terminator(row)
            if terminator is not None and blocks:
                blocks[-1].terminator = terminator
            elif blocks:
                blocks[-1].instrs.append(parse_instr(row))
        index += 1
        module.functions[name] = Function(name, params, ret, blocks, (start, index))
    for name, origins in module.combined.items():
        tags = {}
        for origin in origins:
            if not module.enums.get(origin):
                tags = {}
                break
            tags.update(module.enums[origin])
        module.enums[name] = tags
    return module


def bits(value, width):
    return f"(_ bv{value % (1 << width)} {width})"


def bool_bv(term):
    return f"(ite {term} #b1 #b0)"


class Types:
    def __init__(self, module):
        self.module = module
        self.cache = {}

    def resolve(self, text):
        text = text.strip()
        found = self.cache.get(text)
        if found is None:
            found = self.parse(text)
            self.cache[text] = found
        return found

    def parse(self, text):
        if text == "void":
            return ("void",)
        if text == "bool":
            return ("bool",)
        if text in INTEGERS:
            width, signed = INTEGERS[text]
            return ("int", width, signed, None)
        if text in ("f32", "f64"):
            return ("float", int(text[1:]))
        match = VECTOR.match(text)
        if match:
            return ("vec", int(match.group(3)), int(match.group(2)), match.group(1))
        if text.startswith("?"):
            return ("opt", self.resolve(text[1:]))
        bang = find_top(text, "!")
        if bang > 0:
            return ("err", text[:bang], self.resolve(text[bang + 1:]))
        if text.startswith("[]"):
            return ("slice", self.resolve(text[2:]))
        match = FIXED.match(text)
        if match:
            return ("arr", int(match.group(1)), self.resolve(match.group(2)))
        if text.startswith("&var "):
            return ("ref", self.resolve(text[5:]))
        if text.startswith("&"):
            return ("ref", self.resolve(text[1:]))
        if text in self.module.constrained:
            base, _ = self.module.constrained[text]
            inner = self.resolve(base)
            if inner[0] == "int":
                return ("int", inner[1], inner[2], text)
            if inner[0] == "float":
                return inner
            return ("opaque", text)
        if text in self.module.structs:
            return ("struct", text)
        if text in self.module.unions:
            return ("union", text)
        if text in self.module.enums:
            return ("enum", text)
        return ("opaque", text)

    def ranges(self, name):
        chain = []
        while name in self.module.constrained:
            base, ranges = self.module.constrained[name]
            if ranges:
                chain.append(ranges)
            name = base
        return chain

    def fields(self, name):
        return [(field_name, self.resolve(type_name)) for field_name, type_name in self.module.structs[name]]

    def variants(self, name):
        return [(variant, self.resolve(payload) if payload else None) for variant, payload in self.module.unions[name]]


def sort_of(ty):
    kind = ty[0]
    if kind == "bool":
        return "Bool"
    if kind == "int":
        return f"(_ BitVec {ty[1]})"
    if kind == "enum":
        return "(_ BitVec 64)"
    if kind == "float":
        return f"(_ BitVec {ty[1]})"
    if kind == "vec":
        return f"(_ BitVec {ty[1] * ty[2]})"
    raise Unsupported("unsupported_type", type_text(ty))


def type_text(ty):
    return ty[1] if ty[0] == "opaque" else str(ty)


def scalar_width(ty):
    if ty[0] == "int":
        return ty[1]
    if ty[0] == "enum":
        return 64
    if ty[0] == "float":
        return ty[1]
    if ty[0] == "vec":
        return ty[1] * ty[2]
    if ty[0] == "bool":
        return 1
    raise Unsupported("unsupported_type", type_text(ty))


def is_scalar(ty):
    return ty[0] in ("bool", "int", "enum", "float", "vec")


class Query:
    def __init__(self):
        self.lines = []
        self.counter = 0
        self.inputs = []
        self.size = 0

    def charge(self, line):
        self.size += len(line)
        if self.size > QUERY_BYTES:
            raise QueryBudgetExceeded(self.size)
        self.lines.append(line)

    def bind(self, expr, sort):
        if not expr.startswith("(") or expr.startswith("(_ bv") or len(expr) < 12:
            return expr
        self.counter += 1
        name = f"v{self.counter}"
        self.charge(f"(define-fun {name} () {sort} {expr})")
        return name

    def declare(self, name, sort):
        self.charge(f"(declare-const {name} {sort})")
        return name


def and_(*terms):
    items = []
    for term in terms:
        if term == "false":
            return "false"
        if term != "true" and term not in items:
            items.append(term)
    if not items:
        return "true"
    if len(items) == 1:
        return items[0]
    return f"(and {' '.join(items)})"


def or_(*terms):
    items = []
    for term in terms:
        if term == "true":
            return "true"
        if term != "false" and term not in items:
            items.append(term)
    if not items:
        return "false"
    if len(items) == 1:
        return items[0]
    return f"(or {' '.join(items)})"


def not_(term):
    if term == "true":
        return "false"
    if term == "false":
        return "true"
    if term.startswith("(not ") and term.endswith(")"):
        return term[5:-1]
    return f"(not {term})"


def ite(cond, then, other):
    if cond == "true" or then == other:
        return then
    if cond == "false":
        return other
    return f"(ite {cond} {then} {other})"


def eq_(left, right):
    if left == right:
        return "true"
    return f"(= {left} {right})"


class Values:
    def __init__(self, types, query):
        self.types = types
        self.query = query

    def default(self, ty):
        kind = ty[0]
        if kind == "bool":
            return "false"
        if is_scalar(ty):
            return bits(0, scalar_width(ty))
        if kind == "struct":
            return ("S", tuple(self.default(sub) for _, sub in self.types.fields(ty[1])))
        if kind == "opt":
            return ("O", "false", self.default(ty[1]))
        if kind == "err":
            return ("E", "false", bits(0, 64), self.default(ty[2]))
        if kind == "union":
            return ("U", bits(0, 64), tuple(self.default(sub) if sub else None for _, sub in self.types.variants(ty[1])))
        if kind == "arr":
            return ("A", tuple(f"((as const (Array (_ BitVec 64) {sort})) {self.default_leaf(sort)})"
                               for sort in self.leaf_sorts(ty[2])))
        if kind == "void":
            return None
        return None

    def default_leaf(self, sort):
        if sort == "Bool":
            return "false"
        width = int(sort.split()[-1].rstrip(")"))
        return bits(0, width)

    def leaf_types(self, ty):
        kind = ty[0]
        if is_scalar(ty):
            return [ty]
        if kind == "struct":
            out = []
            for _, sub in self.types.fields(ty[1]):
                out.extend(self.leaf_types(sub))
            return out
        if kind == "opt":
            return [("bool",)] + self.leaf_types(ty[1])
        if kind == "err":
            return [("bool",), ("enum", ty[1])] + self.leaf_types(ty[2])
        if kind == "union":
            out = [("enum", ty[1])]
            for _, sub in self.types.variants(ty[1]):
                if sub is not None:
                    out.extend(self.leaf_types(sub))
            return out
        if kind == "void":
            return []
        raise Unsupported("unsupported_memory", f"elements of type {type_text(ty)}")

    def leaf_sorts(self, ty):
        return [sort_of(leaf) for leaf in self.leaf_types(ty)]

    def flatten(self, value, ty):
        kind = ty[0]
        if is_scalar(ty):
            return [value if value is not None else self.default(ty)]
        if value is None:
            value = self.default(ty)
        if kind == "struct":
            out = []
            for item, (_, sub) in zip(value[1], self.types.fields(ty[1])):
                out.extend(self.flatten(item, sub))
            return out
        if kind == "opt":
            return [value[1]] + self.flatten(value[2], ty[1])
        if kind == "err":
            return [value[1], value[2]] + self.flatten(value[3], ty[2])
        if kind == "union":
            out = [value[1]]
            for item, (_, sub) in zip(value[2], self.types.variants(ty[1])):
                if sub is not None:
                    out.extend(self.flatten(item, sub))
            return out
        if kind == "void":
            return []
        raise Unsupported("unsupported_memory", f"elements of type {type_text(ty)}")

    def unflatten(self, leaves, ty):
        value, rest = self.take(list(leaves), ty)
        return value

    def take(self, leaves, ty):
        kind = ty[0]
        if is_scalar(ty):
            return leaves[0], leaves[1:]
        if kind == "struct":
            items = []
            for _, sub in self.types.fields(ty[1]):
                item, leaves = self.take(leaves, sub)
                items.append(item)
            return ("S", tuple(items)), leaves
        if kind == "opt":
            item, rest = self.take(leaves[1:], ty[1])
            return ("O", leaves[0], item), rest
        if kind == "err":
            item, rest = self.take(leaves[2:], ty[2])
            return ("E", leaves[0], leaves[1], item), rest
        if kind == "union":
            tag = leaves[0]
            leaves = leaves[1:]
            items = []
            for _, sub in self.types.variants(ty[1]):
                if sub is None:
                    items.append(None)
                    continue
                item, leaves = self.take(leaves, sub)
                items.append(item)
            return ("U", tag, tuple(items)), leaves
        if kind == "void":
            return None, leaves
        raise Unsupported("unsupported_memory", f"elements of type {type_text(ty)}")

    def merge(self, cond, then, other, ty):
        if then == other or cond == "true":
            return then
        if cond == "false":
            return other
        if then is None:
            return other
        if other is None:
            return then
        kind = ty[0]
        if is_scalar(ty):
            return self.query.bind(ite(cond, then, other), sort_of(ty))
        if kind == "struct":
            return ("S", tuple(self.merge(cond, a, b, sub)
                               for a, b, (_, sub) in zip(then[1], other[1], self.types.fields(ty[1]))))
        if kind == "opt":
            return ("O", self.query.bind(ite(cond, then[1], other[1]), "Bool"), self.merge(cond, then[2], other[2], ty[1]))
        if kind == "err":
            return ("E", self.query.bind(ite(cond, then[1], other[1]), "Bool"),
                    self.query.bind(ite(cond, then[2], other[2]), "(_ BitVec 64)"),
                    self.merge(cond, then[3], other[3], ty[2]))
        if kind == "union":
            return ("U", self.query.bind(ite(cond, then[1], other[1]), "(_ BitVec 64)"),
                    tuple(self.merge(cond, a, b, sub) if sub else None
                          for a, b, (_, sub) in zip(then[2], other[2], self.types.variants(ty[1]))))
        if kind == "arr":
            sorts = self.leaf_sorts(ty[2])
            return ("A", tuple(self.query.bind(ite(cond, a, b), f"(Array (_ BitVec 64) {sort})")
                               for a, b, sort in zip(then[1], other[1], sorts)))
        if kind == "slice":
            if then[1] != other[1]:
                raise Unsupported("region_merge", "a phi joins slices of different memory")
            return ("SL", then[1], self.query.bind(ite(cond, then[2], other[2]), "(_ BitVec 64)"),
                    self.query.bind(ite(cond, then[3], other[3]), "(_ BitVec 64)"))
        if kind == "ref":
            if then[1] != other[1] or then[3] != other[3] or (then[2] is None) != (other[2] is None):
                raise Unsupported("region_merge", "a phi joins references to different memory")
            index = then[2] if then[2] is None else self.query.bind(ite(cond, then[2], other[2]), "(_ BitVec 64)")
            return ("R", then[1], index, then[3])
        raise Unsupported("unsupported_type", type_text(ty))

    def equal(self, left, right, ty):
        kind = ty[0]
        if left is None or right is None:
            return "true" if left is right else "false"
        if is_scalar(ty):
            return eq_(left, right)
        if kind == "struct":
            return and_(*[self.equal(a, b, sub) for a, b, (_, sub) in zip(left[1], right[1], self.types.fields(ty[1]))])
        if kind == "opt":
            return and_(eq_(left[1], right[1]), or_(not_(left[1]), self.equal(left[2], right[2], ty[1])))
        if kind == "err":
            return and_(eq_(left[1], right[1]), ite(left[1], eq_(left[2], right[2]), self.equal(left[3], right[3], ty[2])))
        if kind == "union":
            terms = [eq_(left[1], right[1])]
            for position, (a, b, (_, sub)) in enumerate(zip(left[2], right[2], self.types.variants(ty[1]))):
                if sub is not None:
                    terms.append(or_(not_(eq_(left[1], bits(position, 64))), self.equal(a, b, sub)))
            return and_(*terms)
        if kind == "arr":
            return and_(*[eq_(a, b) for a, b in zip(left[1], right[1])])
        if kind == "slice":
            if left[1] != right[1]:
                return "false"
            return and_(eq_(left[2], right[2]), eq_(left[3], right[3]))
        if kind == "ref":
            if left[1] != right[1] or left[3] != right[3]:
                return "false"
            return "true" if left[2] is None and right[2] is None else eq_(left[2], right[2])
        if kind == "void":
            return "true"
        raise Unsupported("unsupported_type", type_text(ty))


@dataclass
class Region:
    rid: str
    elem: tuple
    cell: bool
    count: object = None
    observable: bool = False


class Inputs:
    def __init__(self, types, query, values):
        self.types = types
        self.query = query
        self.values = values
        self.constraints = []
        self.regions = {}
        self.memory = {}
        self.scalars = []
        self.counter = 0

    def fresh(self, sort, label, ty):
        self.counter += 1
        name = self.query.declare(f"i{self.counter}", sort)
        if label is not None:
            self.scalars.append((label, name, ty))
        return name

    def invariant(self, term, ty):
        kind = ty[0]
        if kind == "int" and ty[3]:
            compare = SIGNED_COMPARE if ty[2] else UNSIGNED_COMPARE
            clauses = []
            for ranges in self.types.ranges(ty[3]):
                options = [and_(f"({compare['>=']} {term} {bits(low, ty[1])})", f"({compare['<=']} {term} {bits(high, ty[1])})")
                           for low, high in ranges]
                clauses.append(or_(*options))
            return and_(*clauses)
        if kind == "enum":
            tags = self.types.module.enums[ty[1]]
            if not tags:
                return "true"
            return or_(*[eq_(term, bits(tag, 64)) for tag in sorted(set(tags.values()))])
        return "true"

    def has_invariant(self, ty):
        kind = ty[0]
        if kind in ("int", "enum"):
            return self.invariant("x", ty) != "true"
        if kind in ("opt", "err", "union", "struct"):
            return any(self.has_invariant(leaf) for leaf in self.values.leaf_types(ty))
        return False

    def make(self, ty, label):
        kind = ty[0]
        if is_scalar(ty):
            term = self.fresh(sort_of(ty), label, ty)
            self.constraints.append(self.invariant(term, ty))
            return term
        if kind == "struct":
            return ("S", tuple(self.make(sub, f"{label}.{name}") for name, sub in self.types.fields(ty[1])))
        if kind == "opt":
            has = self.fresh("Bool", f"{label}.has", ("bool",))
            inner = self.guarded(has, ty[1], f"{label}.value")
            return ("O", has, inner)
        if kind == "err":
            failed = self.fresh("Bool", f"{label}.failed", ("bool",))
            code = self.fresh("(_ BitVec 64)", f"{label}.code", ("enum", ty[1]))
            if ty[1] in self.types.module.enums:
                self.constraints.append(or_(not_(failed), self.invariant(code, ("enum", ty[1]))))
            self.constraints.append(or_(failed, eq_(code, bits(0, 64))))
            inner = self.guarded(not_(failed), ty[2], f"{label}.value")
            return ("E", failed, code, inner)
        if kind == "union":
            variants = self.types.variants(ty[1])
            tag = self.fresh("(_ BitVec 64)", f"{label}.tag", ("int", 64, False, None))
            self.constraints.append(f"(bvult {tag} {bits(len(variants), 64)})")
            payloads = []
            for position, (name, sub) in enumerate(variants):
                if sub is None:
                    payloads.append(None)
                    continue
                payloads.append(self.guarded(eq_(tag, bits(position, 64)), sub, f"{label}.{name}"))
            return ("U", tag, tuple(payloads))
        if kind == "slice":
            region = self.region(ty[1], False, None)
            length = self.fresh("(_ BitVec 64)", f"{label}.len", ("int", 64, True, None))
            self.constraints.append(f"(bvule {length} {bits(LIMIT_LEN, 64)})")
            return ("SL", region.rid, bits(0, 64), length)
        if kind == "arr":
            if self.has_invariant(ty[2]):
                raise Unsupported("unsupported_memory", "array elements with a range")
            return ("A", tuple(self.fresh(f"(Array (_ BitVec 64) {sort})", None, None) for sort in self.values.leaf_sorts(ty[2])))
        if kind == "ref":
            target = ty[1]
            if target[0] == "arr":
                region = self.region(target[2], False, target[1])
                return ("R", region.rid, None, ())
            region = self.region(target, True, None, label)
            return ("R", region.rid, None, ())
        if kind == "void":
            return None
        raise Unsupported("unsupported_type", type_text(ty))

    def guarded(self, cond, ty, label):
        before = len(self.constraints)
        value = self.make(ty, label)
        added = self.constraints[before:]
        del self.constraints[before:]
        for clause in added:
            self.constraints.append(or_(not_(cond), clause))
        return value

    def region(self, elem, cell, count, label=None):
        rid = f"m{len(self.regions)}"
        region = Region(rid, elem, cell, count, True)
        self.regions[rid] = region
        if cell:
            self.memory[rid] = self.make(elem, f"*{label}")
        else:
            if self.has_invariant(elem):
                raise Unsupported("unsupported_memory", "slice elements with a range")
            self.memory[rid] = tuple(self.fresh(f"(Array (_ BitVec 64) {sort})", None, None)
                                     for sort in self.values.leaf_sorts(elem))
        return region

    def literal_region(self, data):
        rid = f"lit{len(self.regions)}"
        region = Region(rid, ("int", 8, False, None), False, None, False)
        self.regions[rid] = region
        if data is None:
            self.memory[rid] = (self.fresh("(Array (_ BitVec 64) (_ BitVec 8))", None, None),)
            return region
        content = "((as const (Array (_ BitVec 64) (_ BitVec 8))) #x00)"
        for index, byte in enumerate(data):
            content = f"(store {content} {bits(index, 64)} {bits(byte, 8)})"
        self.memory[rid] = (self.query.bind(content, "(Array (_ BitVec 64) (_ BitVec 8))"),)
        return region


@dataclass
class Outcome:
    returned: str
    trap: str
    stuck: str
    value: object
    memory: dict


@dataclass
class State:
    env: dict
    memory: dict
    alive: str
    faults: list
    stuck: list
    returns: list
    ret_type: tuple


class Side:
    def __init__(self, module, prefix, bound, shared):
        self.module = module
        self.types = shared.types
        self.query = shared.query
        self.values = shared.values
        self.inputs = shared.inputs
        self.shared = shared
        self.prefix = prefix
        self.bound = bound
        self.cyclic = False
        self.active = []
        self.budget = INLINE_BUDGET
        self.locals = 0
        self.analysis = {}

    def analyze(self, function):
        found = self.analysis.get(function.name)
        if found is not None:
            return found
        index = {block.label: position for position, block in enumerate(function.blocks)}
        for block in function.blocks:
            if block.terminator is None:
                raise Unsupported("malformed_ir", f"block {block.label} has no terminator")
        order = []
        back = set()
        state = {}
        stack = [(function.blocks[0].label, iter(successors(function.blocks[0])))]
        state[function.blocks[0].label] = 1
        while stack:
            label, children = stack[-1]
            advanced = False
            for child in children:
                if child not in index:
                    raise Unsupported("malformed_ir", f"branch to unknown block {child}")
                if state.get(child) == 1:
                    back.add((label, child))
                elif child not in state:
                    state[child] = 1
                    stack.append((child, iter(successors(function.blocks[index[child]]))))
                    advanced = True
                    break
            if not advanced:
                state[label] = 2
                order.append(label)
                stack.pop()
        order.reverse()
        defined = {}
        types = {}
        for name, type_name in function.params:
            types[name] = self.types.resolve(type_name)
        for block in function.blocks:
            for instr in block.instrs:
                if instr.result is not None:
                    defined[instr.result[0]] = block.label
                    types[instr.result[0]] = self.types.resolve(instr.result[1])
        escaping = set(name for name, _ in function.params)
        for block in function.blocks:
            used = []
            for instr in block.instrs:
                if instr.op == "phi":
                    escaping.update(value[0] for _, value in instr.detail)
                    continue
                used.extend(arg[0] for arg in instr.args)
                if instr.op == "struct.new":
                    used.extend(value[0] for _, value in instr.detail)
            term = block.terminator
            if term[0] == "branch":
                used.append(term[1][0])
            elif term[0] == "return":
                used.append(term[1][0])
            for name in used:
                if name in defined and defined[name] != block.label:
                    escaping.add(name)
        found = (index, order, back, escaping, types)
        self.analysis[function.name] = found
        return found

    def run_top(self, function, args, memory):
        return self.run(function, args, memory, "true", top=True)

    def run(self, function, args, memory, cond, top=False):
        index, order, back, escaping, types = self.analyze(function)
        if back:
            self.cyclic = True
        rank = {label: position for position, label in enumerate(order)}
        bound = self.bound
        pending = {}
        entry_env = {}
        for (name, _), value in zip(function.params, args):
            entry_env[name] = value
        pending[(function.blocks[0].label, 0)] = [(cond, entry_env, memory, None)]
        faults = []
        stuck = []
        returns = []
        ret_type = self.types.resolve(function.ret)
        for level in range(bound + 1):
            for label in order:
                key = (label, level)
                incoming = pending.pop(key, None)
                if not incoming:
                    continue
                block = function.blocks[index[label]]
                reach = self.query.bind(or_(*[edge[0] for edge in incoming]), "Bool")
                if reach == "false":
                    continue
                env = self.merge_envs(incoming, types)
                memory_in = self.merge_memories(incoming)
                state = State(env, memory_in, reach, faults, stuck, returns, ret_type)
                for instr in block.instrs:
                    if instr.op == "phi":
                        state.env[instr.result[0]] = self.phi(instr, incoming, types[instr.result[0]])
                for instr in block.instrs:
                    if instr.op == "phi":
                        continue
                    self.budget -= 1
                    if self.budget < 0:
                        raise Unsupported("too_large", "the inlined and unrolled body exceeds the encoding budget")
                    self.instr(instr, state, types)
                term = block.terminator
                exits = {name: value for name, value in state.env.items() if name in escaping}
                if term[0] == "return":
                    value = self.operand(term[1], state.env, types)
                    returns.append((state.alive, value, state.memory))
                    continue
                if term[0] == "unreachable":
                    faults.append(state.alive)
                    continue
                if term[0] == "jump":
                    targets = [(term[1], state.alive)]
                else:
                    test = self.operand(term[1], state.env, types)
                    targets = [(term[2], self.query.bind(and_(state.alive, test), "Bool")),
                               (term[3], self.query.bind(and_(state.alive, not_(test)), "Bool"))]
                for target, edge in targets:
                    if edge == "false":
                        continue
                    next_level = level + (1 if (label, target) in back else 0)
                    if next_level > bound:
                        stuck.append(edge)
                        continue
                    pending.setdefault((target, next_level), []).append((edge, exits, state.memory, label))
        returned = self.query.bind(or_(*[item[0] for item in returns]), "Bool")
        value = None
        memory_out = memory
        if returns:
            value = returns[-1][1]
            memory_out = returns[-1][2]
            for alive, item, mem in reversed(returns[:-1]):
                value = self.values.merge(alive, item, value, ret_type)
                memory_out = self.merge_memory(alive, mem, memory_out)
        trap = self.query.bind(or_(*faults), "Bool")
        halt_fail = self.query.bind(or_(*stuck), "Bool")
        return Outcome(returned, trap, halt_fail, value, memory_out)

    def merge_envs(self, incoming, types):
        if len(incoming) == 1:
            return dict(incoming[0][1])
        names = set(incoming[0][1])
        for edge in incoming[1:]:
            names &= set(edge[1])
        env = {}
        for name in names:
            value = incoming[-1][1][name]
            for edge in reversed(incoming[:-1]):
                value = self.values.merge(edge[0], edge[1][name], value, types[name])
            env[name] = value
        return env

    def merge_memories(self, incoming):
        memory = incoming[-1][2]
        for edge in reversed(incoming[:-1]):
            memory = self.merge_memory(edge[0], edge[2], memory)
        return memory

    def merge_memory(self, cond, then, other):
        if then is other:
            return then
        merged = {}
        for rid in dict.fromkeys([*then, *other]):
            if rid not in then:
                merged[rid] = other[rid]
                continue
            if rid not in other:
                merged[rid] = then[rid]
                continue
            a = then[rid]
            b = other[rid]
            if a == b:
                merged[rid] = a
                continue
            region = self.shared.regions[rid]
            if region.cell:
                merged[rid] = self.values.merge(cond, a, b, region.elem)
            else:
                sorts = self.values.leaf_sorts(region.elem)
                merged[rid] = tuple(self.query.bind(ite(cond, x, y), f"(Array (_ BitVec 64) {sort})")
                                    for x, y, sort in zip(a, b, sorts))
        return merged

    def phi(self, instr, incoming, ty):
        chosen = {}
        for label, value in instr.detail:
            chosen.setdefault(label, value)
        result = None
        for edge in reversed(incoming):
            if edge[3] not in chosen:
                raise Unsupported("malformed_ir", f"phi has no value for predecessor {edge[3]}")
            value = self.operand(chosen[edge[3]], edge[1], None, ty)
            result = value if result is None else self.values.merge(edge[0], value, result, ty)
        return result

    def operand(self, arg, env, types, ty=None):
        name, type_name = arg
        if name.startswith("%"):
            if name not in env:
                raise Unsupported("malformed_ir", f"reads {name} before a definition reaches it")
            return env[name]
        if ty is None:
            ty = self.types.resolve(type_name)
        return self.constant(name, ty)

    def constant(self, text, ty):
        kind = ty[0]
        if kind == "void" or text == "void":
            return None
        if kind == "bool":
            if text in ("true", "false"):
                return text
            raise Unsupported("unsupported_const", text)
        if kind in ("int", "enum", "vec") and NUMBER.match(text):
            return bits(literal(text), scalar_width(ty))
        if kind == "float":
            try:
                number = float.fromhex(text) if "0x" in text else float(text)
            except ValueError:
                raise Unsupported("unsupported_const", text)
            raw = struct.unpack("<Q", struct.pack("<d", number))[0] if ty[1] == 64 else struct.unpack("<I", struct.pack("<f", number))[0]
            return bits(raw, ty[1])
        if kind == "slice" and text.startswith('"'):
            return self.shared.literal(text)
        raise Unsupported("unsupported_const", f"{text} of type {type_text(ty)}")

    def fault(self, state, cond):
        if cond == "false":
            return
        hit = self.query.bind(and_(state.alive, cond), "Bool")
        state.faults.append(hit)
        state.alive = self.query.bind(and_(state.alive, not_(cond)), "Bool")

    def define(self, state, instr, value, ty):
        if instr.result is None:
            return
        if isinstance(value, str) and is_scalar(ty):
            value = self.query.bind(value, sort_of(ty))
        state.env[instr.result[0]] = value

    def instr(self, instr, state, types):
        op = instr.op
        result_ty = types.get(instr.result[0]) if instr.result else None
        args = instr.args
        if op.startswith(FLOAT_OPS):
            self.define(state, instr, self.float_op(op, args, state), result_ty)
            return
        if op.startswith(ATOMIC_OPS):
            raise Unsupported("concurrency_atomic", op)
        if op.startswith(SYSTEM_OPS):
            raise Unsupported("sys_intrinsic", op)
        if op.startswith(CONTAINER_OPS):
            raise Unsupported("std_container", op)
        if op.startswith(IO_OPS):
            raise Unsupported("io", op)
        if op == "const":
            self.define(state, instr, self.constant(instr.detail, result_ty), result_ty)
            return
        if op in ("id", "ct.secret", "ct.declassify"):
            self.define(state, instr, self.arg(args[0], state), result_ty)
            return
        if op == "cast":
            self.define(state, instr, self.cast(args[0], result_ty, state), result_ty)
            return
        if op == "cond_fail":
            self.fault(state, self.arg(args[0], state))
            return
        if op == "panic.fail":
            self.fault(state, "true")
            return
        if op.startswith("unary."):
            self.define(state, instr, self.unary(op[6:], args[0], state), result_ty)
            return
        if op.startswith("binary."):
            self.define(state, instr, self.binary(op[7:], args, state), result_ty)
            return
        if op.startswith("int."):
            self.define(state, instr, self.intrinsic(op, args, result_ty, state), result_ty)
            return
        if op.startswith("vector."):
            self.vector(op, instr, state, result_ty)
            return
        if op == "call.indirect":
            raise Unsupported("indirect_unknown", op)
        if op.startswith("call."):
            if instr.extern:
                self.define(state, instr, self.extern_call(op[5:], args, state), result_ty)
                return
            self.define(state, instr, self.call(op[5:], args, state, result_ty), result_ty)
            return
        if op.startswith("func.addr."):
            raise Unsupported("indirect_unknown", op)
        if op == "struct.new":
            fields = self.types.fields(result_ty[1])
            given = {name: value for name, value in instr.detail}
            items = []
            for name, sub in fields:
                items.append(self.arg(given[name], state) if name in given else self.values.default(sub))
            self.define(state, instr, ("S", tuple(items)), result_ty)
            return
        if op.startswith("field.ref.set."):
            target = self.arg(args[0], state)
            pointee = self.arg_type(args[0])[1]
            position, _ = self.field_of(pointee, op[len("field.ref.set."):])
            self.store(state, target, (("f", position),), self.arg(args[1], state))
            return
        if op.startswith("field.ref."):
            target = self.arg(args[0], state)
            pointee = self.arg_type(args[0])[1]
            position, _ = self.field_of(pointee, op[len("field.ref."):])
            self.define(state, instr, self.load(state, target, (("f", position),)), result_ty)
            return
        if op.startswith("field.addr."):
            target = self.reference(self.arg(args[0], state))
            pointee = self.arg_type(args[0])[1]
            position, _ = self.field_of(pointee, op[len("field.addr."):])
            self.define(state, instr, ("R", target[1], target[2], target[3] + (("f", position),)), result_ty)
            return
        if op.startswith("field.set."):
            value = self.arg(args[0], state)
            position, _ = self.field_of(self.arg_type(args[0]), op[len("field.set."):])
            items = list(value[1])
            items[position] = self.arg(args[1], state)
            self.define(state, instr, ("S", tuple(items)), result_ty)
            return
        if op.startswith("field."):
            value = self.arg(args[0], state)
            ty = self.arg_type(args[0])
            if ty[0] != "struct":
                raise Unsupported("unsupported_type", f"field of {type_text(ty)}")
            position, _ = self.field_of(ty, op[len("field."):])
            self.define(state, instr, value[1][position], result_ty)
            return
        if op == "ref.load" or op == "union.load":
            self.define(state, instr, self.load(state, self.arg(args[0], state), ()), result_ty)
            return
        if op == "ref.store":
            self.store(state, self.arg(args[0], state), (), self.arg(args[1], state))
            return
        if op == "local.slot":
            self.define(state, instr, self.local(self.arg(args[0], state), self.arg_type(args[0]), state), result_ty)
            return
        if op == "buffer.new":
            self.define(state, instr, self.values.default(result_ty), result_ty)
            return
        if op == "buffer.addr":
            target = self.reference(self.arg(args[0], state))
            if target[2] is not None or target[3]:
                raise Unsupported("unsupported_memory", "an array inside another value")
            index = self.index(self.arg(args[1], state), self.arg_type(args[1]))
            self.define(state, instr, ("R", target[1], index, ()), result_ty)
            return
        if op == "buffer.as_bytes":
            target = self.reference(self.arg(args[0], state))
            region = self.shared.regions[target[1]]
            pointee = self.arg_type(args[0])[1]
            if (target[2] is not None or target[3] or region.cell or pointee[0] != "arr"
                    or pointee[2] != region.elem or result_ty != ("slice", region.elem)):
                raise Unsupported("unsupported_memory", "incompatible buffer view")
            self.define(state, instr, ("SL", target[1], bits(0, 64), bits(pointee[1], 64)), result_ty)
            return
        if op == "slice.len":
            self.define(state, instr, self.arg(args[0], state)[3], result_ty)
            return
        if op == "slice.index":
            view = self.arg(args[0], state)
            index = self.index(self.arg(args[1], state), self.arg_type(args[1]))
            self.define(state, instr, self.load(state, ("R", view[1], f"(bvadd {view[2]} {index})", ()), ()), result_ty)
            return
        if op == "slice.store":
            view = self.arg(args[0], state)
            index = self.index(self.arg(args[1], state), self.arg_type(args[1]))
            self.store(state, ("R", view[1], f"(bvadd {view[2]} {index})", ()), (), self.arg(args[2], state))
            return
        if op == "slice.slice":
            view = self.arg(args[0], state)
            low = self.index(self.arg(args[1], state), self.arg_type(args[1]))
            high = self.index(self.arg(args[2], state), self.arg_type(args[2]))
            offset = self.query.bind(f"(bvadd {view[2]} {low})", "(_ BitVec 64)")
            length = self.query.bind(f"(bvsub {high} {low})", "(_ BitVec 64)")
            self.define(state, instr, ("SL", view[1], offset, length), result_ty)
            return
        if op in ("slice.ptr", "slice.from_ptr") or op.startswith("ptr."):
            raise Unsupported("raw_pointer", op)
        if op == "opt.null":
            self.define(state, instr, ("O", "false", self.values.default(result_ty[1])), result_ty)
            return
        if op == "opt.some":
            self.define(state, instr, ("O", "true", self.arg(args[0], state)), result_ty)
            return
        if op == "opt.has":
            self.define(state, instr, self.arg(args[0], state)[1], result_ty)
            return
        if op == "opt.value":
            self.define(state, instr, self.arg(args[0], state)[2], result_ty)
            return
        if op == "error.ok":
            payload = self.arg(args[0], state) if args else self.values.default(result_ty[2])
            self.define(state, instr, ("E", "false", bits(0, 64), payload), result_ty)
            return
        if op == "error.error":
            self.define(state, instr, ("E", "true", self.arg(args[0], state), self.values.default(result_ty[2])), result_ty)
            return
        if op == "error.has":
            self.define(state, instr, not_(self.arg(args[0], state)[1]), result_ty)
            return
        if op == "error.code":
            self.define(state, instr, self.arg(args[0], state)[2], result_ty)
            return
        if op == "error.value":
            self.define(state, instr, self.arg(args[0], state)[3], result_ty)
            return
        if op == "error.try":
            if any(text.startswith("cleanup") for text in instr.detail):
                raise Unsupported("unsupported_op:error.try", "with cleanups")
            value = self.arg(args[0], state)
            if state.ret_type[0] != "err":
                raise Unsupported("malformed_ir", "error.try in a function that returns no error union")
            failed = self.query.bind(and_(state.alive, value[1]), "Bool")
            early = ("E", "true", value[2], self.values.default(state.ret_type[2]))
            state.returns.append((failed, early, state.memory))
            state.alive = self.query.bind(and_(state.alive, not_(value[1])), "Bool")
            self.define(state, instr, value[3], result_ty)
            return
        if op == "union.new":
            variants = self.types.variants(result_ty[1])
            name = instr.detail[-1]
            position = [variant for variant, _ in variants].index(name)
            payloads = [self.values.default(sub) if sub else None for _, sub in variants]
            if args:
                payloads[position] = self.arg(args[0], state)
            self.define(state, instr, ("U", bits(position, 64), tuple(payloads)), result_ty)
            return
        if op == "union.tag":
            value = self.arg(args[0], state)
            self.define(state, instr, self.resize(value[1], 64, scalar_width(result_ty), False), result_ty)
            return
        if op == "union.payload":
            value = self.arg(args[0], state)
            position = self.variant_of(self.arg_type(args[0]), instr.detail[-1])
            self.define(state, instr, value[2][position], result_ty)
            return
        if op == "union.payload_ref":
            target = self.reference(self.arg(args[0], state))
            position = self.variant_of(self.arg_type(args[0])[1], instr.detail[-1])
            self.define(state, instr, ("R", target[1], target[2], target[3] + (("u", position),)), result_ty)
            return
        raise Unsupported(f"unsupported_op:{op}")

    def arg(self, arg, state):
        return self.operand(arg, state.env, None)

    def floats(self, op):
        if self.shared.floats is None:
            raise Unsupported("float_arith", op)
        return self.shared.floats

    def float_op(self, op, args, state):
        floats = self.floats(op)
        values = [self.arg(arg, state) for arg in args]
        width = scalar_width(self.arg_type(args[0]))
        kind = op[len("float."):]
        if kind in ("bits", "from_bits"):
            return values[0]
        if kind == "fma":
            return floats.fma(values[0], values[1], values[2], width)
        return floats.unary(kind, values[0], width)

    def extern_call(self, name, args, state):
        opaque = self.shared.opaque
        if opaque is None or "world" not in state.memory:
            raise Unsupported("extern_call", name)
        signature = opaque.lookup(name)
        if signature is None:
            raise Unsupported("extern_call", name)
        values = [self.arg(arg, state) for arg in args]
        result, world = opaque.call(signature, state.memory["world"], values)
        state.memory = dict(state.memory)
        state.memory["world"] = world
        return result

    def arg_type(self, arg):
        return self.types.resolve(arg[1])

    def field_of(self, ty, name):
        if ty[0] != "struct":
            raise Unsupported("unsupported_type", f"field {name} of {type_text(ty)}")
        for position, (field_name, sub) in enumerate(self.types.fields(ty[1])):
            if field_name == name:
                return position, sub
        raise Unsupported("malformed_ir", f"no field {name} in {ty[1]}")

    def variant_of(self, ty, name):
        if ty[0] != "union":
            raise Unsupported("unsupported_type", f"payload {name} of {type_text(ty)}")
        for position, (variant, _) in enumerate(self.types.variants(ty[1])):
            if variant == name:
                return position
        raise Unsupported("malformed_ir", f"no variant {name} in {ty[1]}")

    def index(self, term, ty):
        if ty[0] != "int":
            raise Unsupported("unsupported_type", f"index of type {type_text(ty)}")
        return self.resize(term, ty[1], 64, ty[2])

    def resize(self, term, source, target, signed):
        if source == target:
            return term
        if target < source:
            return f"((_ extract {target - 1} 0) {term})"
        grow = "sign_extend" if signed else "zero_extend"
        return f"((_ {grow} {target - source}) {term})"

    def local(self, value, ty, state):
        self.locals += 1
        rid = f"{self.prefix}l{self.locals}"
        if ty[0] == "arr":
            region = Region(rid, ty[2], False, ty[1])
            self.shared.regions[rid] = region
            state.memory = dict(state.memory)
            state.memory[rid] = value[1]
            return ("R", rid, None, ())
        region = Region(rid, ty, True)
        self.shared.regions[rid] = region
        state.memory = dict(state.memory)
        state.memory[rid] = value
        return ("R", rid, None, ())

    def element_type(self, region, path):
        ty = region.elem
        for kind, position in path:
            if kind == "f":
                ty = self.types.fields(ty[1])[position][1]
            else:
                ty = self.types.variants(ty[1])[position][1]
        return ty

    def leaf_range(self, ty, path):
        start = 0
        for kind, position in path:
            if kind == "f":
                fields = self.types.fields(ty[1])
                for _, sub in fields[:position]:
                    start += len(self.values.leaf_types(sub))
                ty = fields[position][1]
            else:
                start += 1
                variants = self.types.variants(ty[1])
                for _, sub in variants[:position]:
                    if sub is not None:
                        start += len(self.values.leaf_types(sub))
                ty = variants[position][1]
        return start, start + len(self.values.leaf_types(ty)), ty

    def reference(self, value):
        if not isinstance(value, tuple) or not value or value[0] != "R":
            raise Unsupported("unsupported_memory", "an address of a value that is not a reference")
        return value

    def content(self, state, rid):
        if rid in state.memory:
            return state.memory[rid]
        return self.shared.inputs.memory[rid]

    def load(self, state, target, extra):
        if target is None or target[0] != "R":
            raise Unsupported("unsupported_memory", "a load through a value that is not a reference")
        region = self.shared.regions[target[1]]
        path = target[3] + extra
        content = self.content(state, target[1])
        if region.cell:
            value = content
            for kind, position in path:
                value = value[1][position] if kind == "f" else value[2][position]
            return value
        if target[2] is None:
            if path:
                raise Unsupported("unsupported_memory", "a field of a whole array")
            return ("A", content)
        start, end, ty = self.leaf_range(region.elem, path)
        sorts = self.values.leaf_sorts(region.elem)
        leaves = [self.query.bind(f"(select {content[at]} {target[2]})", sorts[at]) for at in range(start, end)]
        return self.values.unflatten(leaves, ty)

    def store(self, state, target, extra, value):
        if target is None or target[0] != "R":
            raise Unsupported("unsupported_memory", "a store through a value that is not a reference")
        region = self.shared.regions[target[1]]
        path = target[3] + extra
        content = self.content(state, target[1])
        state.memory = dict(state.memory)
        if region.cell:
            state.memory[target[1]] = self.replace(content, path, value, region.elem)
            return
        if target[2] is None:
            if path:
                raise Unsupported("unsupported_memory", "a field of a whole array")
            state.memory[target[1]] = value[1]
            return
        start, end, ty = self.leaf_range(region.elem, path)
        sorts = self.values.leaf_sorts(region.elem)
        leaves = self.values.flatten(value, ty)
        updated = list(content)
        for offset, at in enumerate(range(start, end)):
            updated[at] = self.query.bind(f"(store {content[at]} {target[2]} {leaves[offset]})",
                                          f"(Array (_ BitVec 64) {sorts[at]})")
        state.memory[target[1]] = tuple(updated)

    def replace(self, content, path, value, ty):
        if not path:
            return value
        kind, position = path[0]
        if content is None:
            content = self.values.default(ty)
        if kind == "f":
            sub = self.types.fields(ty[1])[position][1]
            items = list(content[1])
            items[position] = self.replace(items[position], path[1:], value, sub)
            return ("S", tuple(items))
        sub = self.types.variants(ty[1])[position][1]
        items = list(content[2])
        items[position] = self.replace(items[position], path[1:], value, sub)
        return ("U", content[1], tuple(items))

    def cast(self, arg, target, state):
        value = self.arg(arg, state)
        source = self.arg_type(arg)
        if source == target:
            return value
        if source[0] == "float" or target[0] == "float":
            floats = self.floats("cast")
            if source[0] == "float" and target[0] == "float":
                return floats.resize(value, source[1], target[1])
            if source[0] == "int" and target[0] == "float":
                return floats.from_int(value, source[1], source[2], target[1])
            raise Unsupported("float_arith", f"cast {type_text(source)} to {type_text(target)}")
        if source[0] in ("int", "enum") and target[0] in ("int", "enum"):
            signed = source[0] == "int" and source[2]
            return self.resize(value, scalar_width(source), scalar_width(target), signed)
        if source[0] == "bool" and target[0] in ("int", "enum"):
            return self.resize(bool_bv(value), 1, scalar_width(target), False)
        if source[0] == "ref" and target[0] == "ref" and self.values.leaf_types(source[1]) == self.values.leaf_types(target[1]):
            return value
        if source[0] == target[0] == "slice" and source[1] == target[1]:
            return value
        if source[0] == target[0] and source[0] in ("opt", "err", "struct", "union", "vec") and \
                self.values.leaf_types(source) == self.values.leaf_types(target):
            return value
        raise Unsupported("unsupported_cast", f"{type_text(source)} to {type_text(target)}")

    def unary(self, operator, arg, state):
        value = self.arg(arg, state)
        ty = self.arg_type(arg)
        if ty[0] == "float":
            if operator != "-":
                raise Unsupported("float_arith", f"unary {operator}")
            return self.floats("unary").unary("neg", value, ty[1])
        if operator == "!":
            if ty[0] == "bool":
                return not_(value)
            return f"(bvnot {value})"
        if operator == "~":
            return f"(bvnot {value})"
        if operator == "-":
            if ty[0] == "vec":
                return self.lanes(ty, lambda lane: f"(bvneg {lane})", value)
            return f"(bvneg {value})"
        raise Unsupported(f"unsupported_op:unary.{operator}")

    def lanes(self, ty, build, *vectors):
        count, width = ty[1], ty[2]
        parts = []
        for lane in reversed(range(count)):
            pieces = [f"((_ extract {lane * width + width - 1} {lane * width}) {vector})" for vector in vectors]
            parts.append(build(*pieces))
        return f"(concat {' '.join(parts)})" if len(parts) > 1 else parts[0]

    def binary(self, operator, args, state):
        left = self.arg(args[0], state)
        right = self.arg(args[1], state)
        ty = self.arg_type(args[0])
        kind = ty[0]
        if kind == "float":
            floats = self.floats(f"binary {operator}")
            if operator in FLOAT_ARITHMETIC:
                return floats.arithmetic(FLOAT_ARITHMETIC[operator], left, right, ty[1])
            return floats.compare(operator, left, right, ty[1])
        if kind == "vec" and ty[3] == "f":
            raise Unsupported("float_arith", f"binary {operator}")
        if kind == "bool":
            if operator in ("&", "and"):
                return and_(left, right)
            if operator in ("|", "or"):
                return or_(left, right)
            if operator in ("^", "!="):
                return f"(xor {left} {right})"
            if operator == "==":
                return eq_(left, right) if left != right else "true"
            raise Unsupported(f"unsupported_op:binary.{operator} on bool")
        if kind not in ("int", "enum", "vec"):
            if operator in ("==", "!=") and is_scalar(ty):
                test = eq_(left, right)
                return test if operator == "==" else not_(test)
            raise Unsupported("unsupported_type", f"binary {operator} on {type_text(ty)}")
        signed = kind == "int" and ty[2]
        if kind == "vec":
            signed = ty[3] == "i"
            if operator in BITWISE:
                return f"({BITWISE[operator]} {left} {right})"
            if operator in ARITHMETIC:
                return self.lanes(ty, lambda a, b: f"({ARITHMETIC[operator]} {a} {b})", left, right)
            raise Unsupported(f"unsupported_op:binary.{operator} on vectors")
        if operator in ARITHMETIC:
            return f"({ARITHMETIC[operator]} {left} {right})"
        if operator in BITWISE:
            return f"({BITWISE[operator]} {left} {right})"
        if operator in ("==", "!="):
            test = eq_(left, right)
            if left == right:
                test = "true"
            return test if operator == "==" else not_(test)
        if operator in SIGNED_COMPARE:
            table = SIGNED_COMPARE if signed else UNSIGNED_COMPARE
            return f"({table[operator]} {left} {right})"
        width = scalar_width(ty)
        if operator in ("/", "%"):
            self.fault(state, eq_(right, bits(0, width)))
            if signed:
                function = "bvsdiv" if operator == "/" else "bvsrem"
            else:
                function = "bvudiv" if operator == "/" else "bvurem"
            return f"({function} {left} {right})"
        if operator in ("<<", ">>"):
            amount = self.arg_type(args[1])
            return self.shift(operator, left, right, width, signed, scalar_width(amount))
        raise Unsupported(f"unsupported_op:binary.{operator}")

    def shift(self, operator, left, right, width, signed, amount_width):
        too_far = f"(bvuge {right} {bits(width, amount_width)})" if width < (1 << amount_width) else "false"
        moved = self.resize(right, amount_width, width, False)
        if operator == "<<":
            return ite(too_far, bits(0, width), f"(bvshl {left} {moved})")
        if signed:
            fill = f"(ite (bvslt {left} {bits(0, width)}) {bits(-1, width)} {bits(0, width)})"
            return ite(too_far, fill, f"(bvashr {left} {moved})")
        return ite(too_far, bits(0, width), f"(bvlshr {left} {moved})")

    def intrinsic(self, op, args, result_ty, state):
        values = [self.arg(arg, state) for arg in args]
        ty = self.arg_type(args[0])
        if op in ("int.popcount", "int.ctz", "int.clz", "int.bswap"):
            if ty[0] == "vec":
                return self.lanes(ty, lambda lane: self.scalar_intrinsic(op, lane, ty[2]), values[0])
            return self.scalar_intrinsic(op, values[0], scalar_width(ty))
        a, b = values[0], values[1]
        fields = [name for name, _ in self.types.fields(result_ty[1])]
        if op == "int.mul_wide":
            product = self.query.bind(f"(bvmul ((_ zero_extend 64) {a}) ((_ zero_extend 64) {b}))", "(_ BitVec 128)")
            parts = {"lo": f"((_ extract 63 0) {product})", "hi": f"((_ extract 127 64) {product})"}
            return ("S", tuple(self.query.bind(parts[name], "(_ BitVec 64)") for name in fields))
        carry_in = f"(ite (= {values[2]} {bits(0, 64)}) {bits(0, 65)} {bits(1, 65)})"
        if op == "int.add_carry":
            total = self.query.bind(f"(bvadd ((_ zero_extend 1) {a}) ((_ zero_extend 1) {b}) {carry_in})", "(_ BitVec 65)")
            parts = {"value": f"((_ extract 63 0) {total})", "carry": f"((_ zero_extend 63) ((_ extract 64 64) {total}))"}
            return ("S", tuple(self.query.bind(parts[name], "(_ BitVec 64)") for name in fields))
        if op == "int.sub_borrow":
            taken = f"(bvadd ((_ zero_extend 1) {b}) {carry_in})"
            parts = {"value": f"((_ extract 63 0) (bvsub ((_ zero_extend 1) {a}) {taken}))",
                     "carry": f"(ite (bvult ((_ zero_extend 1) {a}) {taken}) {bits(1, 64)} {bits(0, 64)})"}
            return ("S", tuple(self.query.bind(parts[name], "(_ BitVec 64)") for name in fields))
        raise Unsupported(f"unsupported_op:{op}")

    def scalar_intrinsic(self, op, value, width):
        if op == "int.popcount":
            terms = [f"((_ zero_extend {width - 1}) ((_ extract {bit} {bit}) {value}))" for bit in range(width)]
            return f"(bvadd {' '.join(terms)})" if len(terms) > 1 else terms[0]
        if op == "int.ctz":
            out = bits(width, width)
            for bit in reversed(range(width)):
                out = f"(ite (= ((_ extract {bit} {bit}) {value}) #b1) {bits(bit, width)} {out})"
            return out
        if op == "int.clz":
            out = bits(width, width)
            for bit in range(width):
                out = f"(ite (= ((_ extract {bit} {bit}) {value}) #b1) {bits(width - 1 - bit, width)} {out})"
            return out
        if op == "int.bswap":
            parts = [f"((_ extract {byte * 8 + 7} {byte * 8}) {value})" for byte in range(width // 8)]
            return f"(concat {' '.join(parts)})" if len(parts) > 1 else parts[0]
        raise Unsupported(f"unsupported_op:{op}")

    def vector(self, op, instr, state, result_ty):
        args = instr.args
        values = [self.arg(arg, state) for arg in args]
        kinds = [self.arg_type(arg) for arg in args]
        if any(ty[0] == "float" or (ty[0] == "vec" and ty[3] == "f") for ty in kinds + [result_ty or ("void",)]):
            raise Unsupported("float_arith", op)
        base, _, predicate = op.partition(".")[2].partition(".")
        if base == "new":
            parts = [self.resize(value, scalar_width(ty), result_ty[2], False) for value, ty in zip(values, kinds)]
            self.define(state, instr, f"(concat {' '.join(reversed(parts))})" if len(parts) > 1 else parts[0], result_ty)
            return
        if base == "lane":
            ty = kinds[0]
            lane = literal(instr.detail[-1])
            self.define(state, instr, f"((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2]}) {values[0]})", result_ty)
            return
        if base == "load":
            view = values[0]
            offset = self.index(values[1], kinds[1])
            region = self.shared.regions[view[1]]
            if region.cell:
                raise Unsupported("unsupported_memory", "a vector load from a single value")
            elem_width = scalar_width(region.elem)
            sorts = self.values.leaf_sorts(region.elem)
            if len(sorts) != 1:
                raise Unsupported("unsupported_memory", "a vector load of compound elements")
            parts = []
            for lane in range(result_ty[1]):
                parts.append(f"(select {self.content(state, view[1])[0]} (bvadd {view[2]} {offset} {bits(lane, 64)}))")
            if elem_width != result_ty[2]:
                raise Unsupported("unsupported_memory", "a vector load that changes the lane width")
            self.define(state, instr, f"(concat {' '.join(reversed(parts))})", result_ty)
            return
        if base == "store":
            view = values[0]
            offset = self.index(values[1], kinds[1])
            ty = kinds[2]
            for lane in range(ty[1]):
                piece = f"((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2]}) {values[2]})"
                address = self.query.bind(f"(bvadd {view[2]} {offset} {bits(lane, 64)})", "(_ BitVec 64)")
                self.store(state, ("R", view[1], address, ()), (), self.query.bind(piece, f"(_ BitVec {ty[2]})"))
            return
        if base == "compare":
            ty = kinds[0]
            out_width = result_ty[2]
            ones = bits(-1, out_width)
            zero = bits(0, out_width)
            signed = ty[3] == "i"
            if predicate == "==":
                test = lambda a, b: f"(ite (= {a} {b}) {ones} {zero})"
            elif predicate in SIGNED_COMPARE:
                table = SIGNED_COMPARE if signed else UNSIGNED_COMPARE
                test = lambda a, b: f"(ite ({table[predicate]} {a} {b}) {ones} {zero})"
            else:
                raise Unsupported(f"unsupported_op:{op}")
            self.define(state, instr, self.lanes(ty, test, values[0], values[1]), result_ty)
            return
        if base == "select":
            if predicate or len(values) != 3:
                raise Unsupported(f"unsupported_op:{op}")
            mask_ty = kinds[0]
            ty = result_ty
            parts = []
            for lane in reversed(range(ty[1])):
                mask = f"((_ extract {lane * mask_ty[2] + mask_ty[2] - 1} {lane * mask_ty[2]}) {values[0]})"
                a = f"((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2]}) {values[1]})"
                b = f"((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2]}) {values[2]})"
                parts.append(f"(ite (= {mask} {bits(0, mask_ty[2])}) {b} {a})")
            self.define(state, instr, f"(concat {' '.join(parts)})", ty)
            return
        if base in ("all", "any"):
            ty = kinds[0]
            tests = [f"(not (= ((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2]}) {values[0]}) {bits(0, ty[2])}))"
                     for lane in range(ty[1])]
            self.define(state, instr, and_(*tests) if base == "all" else or_(*tests), result_ty)
            return
        if base == "bitmask":
            ty = kinds[0]
            parts = [f"((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2] + ty[2] - 1}) {values[0]})" for lane in reversed(range(ty[1]))]
            mask = f"(concat {' '.join(parts)})"
            self.define(state, instr, self.resize(mask, ty[1], scalar_width(result_ty), False), result_ty)
            return
        if base == "reduce_add":
            ty = kinds[0]
            width = scalar_width(result_ty)
            terms = [self.resize(f"((_ extract {lane * ty[2] + ty[2] - 1} {lane * ty[2]}) {values[0]})", ty[2], width, ty[3] == "i")
                     for lane in range(ty[1])]
            self.define(state, instr, f"(bvadd {' '.join(terms)})", result_ty)
            return
        if base == "shr4":
            ty = kinds[0]
            self.define(state, instr, self.lanes(ty, lambda lane: f"(bvlshr {lane} {bits(4, ty[2])})", values[0]), result_ty)
            return
        if base in ("tbl16", "lookup_nibble"):
            ty = result_ty
            table = values[0]
            parts = []
            for lane in reversed(range(ty[1])):
                index = f"((_ extract {lane * 8 + 7} {lane * 8}) {values[1]})"
                group = (lane // 16) * 16 if base == "lookup_nibble" else 0
                choice = bits(0, 8)
                for entry in reversed(range(16)):
                    slot = group + entry
                    byte = f"((_ extract {slot * 8 + 7} {slot * 8}) {table})"
                    key = f"(bvand {index} {bits(15, 8)})" if base == "lookup_nibble" else index
                    choice = f"(ite (= {key} {bits(entry, 8)}) {byte} {choice})"
                parts.append(choice)
            self.define(state, instr, f"(concat {' '.join(parts)})", ty)
            return
        if base == "sdot":
            acc_ty, a_ty, b_ty = kinds
            lanes = acc_ty[1]
            chunks = a_ty[1] // (4 * lanes)
            parts = []
            for lane in reversed(range(lanes)):
                terms = [f"((_ extract {lane * 32 + 31} {lane * 32}) {values[0]})"]
                for chunk in range(chunks):
                    for step in range(4):
                        at = chunk * 4 * lanes + 4 * lane + step
                        x = self.resize(f"((_ extract {at * 8 + 7} {at * 8}) {values[1]})", 8, 32, a_ty[3] == "i")
                        y = self.resize(f"((_ extract {at * 8 + 7} {at * 8}) {values[2]})", 8, 32, b_ty[3] == "i")
                        terms.append(f"(bvmul {x} {y})")
                parts.append(f"(bvadd {' '.join(terms)})")
            self.define(state, instr, f"(concat {' '.join(parts)})", result_ty)
            return
        if base == "convert":
            if len(values) == 2 and not instr.detail:
                self.define(state, instr, f"(concat {values[1]} {values[0]})", result_ty)
                return
            ty = kinds[0]
            if scalar_width(ty) == scalar_width(result_ty) and not instr.detail:
                self.define(state, instr, values[0], result_ty)
                return
            if scalar_width(result_ty) == 2 * scalar_width(ty) and not instr.detail:
                self.define(state, instr, f"(concat {values[0]} {values[0]})", result_ty)
                return
            raise Unsupported(f"unsupported_op:{op}")
        if base == "pair":
            self.define(state, instr, f"(concat {values[1]} {values[0]})", result_ty)
            return
        raise Unsupported(f"unsupported_op:{op}")

    def call(self, name, args, state, result_ty):
        callee = self.module.functions.get(name)
        if callee is None:
            raise Unsupported("extern_call", name)
        if name in self.active:
            raise Unsupported("recursive", name)
        values = [self.arg(arg, state) for arg in args]
        if len(values) != len(callee.params):
            raise Unsupported("malformed_ir", f"call {name} passes {len(values)} args to {len(callee.params)} params")
        self.active.append(name)
        try:
            outcome = self.run(callee, values, state.memory, state.alive)
        finally:
            self.active.pop()
        if outcome.trap != "false":
            state.faults.append(outcome.trap)
        if outcome.stuck != "false":
            state.stuck.append(outcome.stuck)
        state.alive = outcome.returned
        state.memory = outcome.memory
        return outcome.value


def successors(block):
    term = block.terminator
    if term is None:
        return []
    if term[0] == "jump":
        return [term[1]]
    if term[0] == "branch":
        return [term[2], term[3]]
    return []


class Shared:
    def __init__(self, module):
        self.types = Types(module)
        self.query = Query()
        self.values = Values(self.types, self.query)
        self.inputs = Inputs(self.types, self.query, self.values)
        self.regions = self.inputs.regions
        self.literals = {}
        self.floats = None
        self.opaque = None

    def literal(self, text):
        found = self.literals.get(text)
        if found is None:
            try:
                data = bytes(text[1:-1], "utf-8").decode("unicode_escape").encode("latin-1")
            except (UnicodeDecodeError, UnicodeEncodeError):
                data = None
            region = self.inputs.literal_region(data)
            length = len(data) if data is not None else len(text[1:-1].encode())
            found = ("SL", region.rid, bits(0, 64), bits(length, 64))
            self.literals[text] = found
        return found


@dataclass
class Problem:
    script: list
    check: str
    shown: list
    bounded: bool


def build(name, pre, post, steps):
    pre_function = pre.functions[name]
    post_function = post.functions[name]
    if [type_name for _, type_name in pre_function.params] != [type_name for _, type_name in post_function.params] or \
            pre_function.ret != post_function.ret:
        raise Unsupported("malformed_ir", "the optimized signature differs")
    shared = Shared(pre)
    args = []
    for position, (param, type_name) in enumerate(pre_function.params):
        args.append(shared.inputs.make(shared.types.resolve(type_name), param.lstrip("%")))
    memory = dict(shared.inputs.memory)
    pre_side = Side(pre, "a", steps, shared)
    pre_outcome = pre_side.run_top(pre_function, args, memory)
    post_side = Side(post, "b", 4 * steps + 2 * len(post_function.blocks), shared)
    post_outcome = post_side.run_top(post_function, args, memory)
    query = shared.query
    ret_ty = shared.types.resolve(pre_function.ret)
    if ret_ty[0] == "opaque":
        raise Unsupported("unsupported_type", ret_ty[1])
    pre_halted = or_(pre_outcome.trap, pre_outcome.returned)
    post_halted = or_(post_outcome.trap, post_outcome.returned)
    same_ret = shared.values.equal(pre_outcome.value, post_outcome.value, ret_ty) if pre_outcome.value is not None or \
        post_outcome.value is not None else "true"
    same_memory = []
    for rid, region in shared.regions.items():
        if not region.observable:
            continue
        before = pre_outcome.memory.get(rid)
        after = post_outcome.memory.get(rid)
        if region.cell:
            same_memory.append(shared.values.equal(before, after, region.elem))
        else:
            same_memory.extend(eq_(a, b) for a, b in zip(before, after))
    query.lines.append(f"(define-fun pre_trap () Bool {pre_outcome.trap})")
    query.lines.append(f"(define-fun post_trap () Bool {post_outcome.trap})")
    query.lines.append(f"(define-fun pre_halted () Bool {pre_halted})")
    query.lines.append(f"(define-fun post_halted () Bool {post_halted})")
    query.lines.append(f"(define-fun same_ret () Bool {same_ret})")
    query.lines.append(f"(define-fun same_memory () Bool {and_(*same_memory)})")
    shown = []
    if pre_outcome.value is not None and isinstance(pre_outcome.value, str) and is_scalar(ret_ty):
        query.lines.append(f"(define-fun pre_ret () {sort_of(ret_ty)} {pre_outcome.value})")
        query.lines.append(f"(define-fun post_ret () {sort_of(ret_ty)} {post_outcome.value})")
        shown = ["pre_ret", "post_ret"]
    for clause in shared.inputs.constraints:
        if clause != "true":
            query.lines.append(f"(assert {clause})")
    query.lines.append("(assert pre_halted)")
    check = ("(or (not post_halted) (not (= pre_trap post_trap)) "
             "(and (not pre_trap) (or (not same_ret) (not same_memory))))")
    inputs = [(label, symbol, ty) for label, symbol, ty in shared.inputs.scalars]
    return Problem(query.lines, check, (inputs, shown, ret_ty), pre_side.cyclic or post_side.cyclic)


def z3_memory_mb():
    value = int(os.environ.get("TV_Z3_MEMORY_MB", Z3_MEMORY_MB))
    if not 64 <= value <= Z3_MEMORY_CEILING_MB:
        raise SystemExit(f"tv-ssa: TV_Z3_MEMORY_MB must be between 64 and {Z3_MEMORY_CEILING_MB}")
    return value


def z3_command(z3):
    return [z3, "-in", "-smt2", f"-memory:{z3_memory_mb()}"]


class Solver:
    def __init__(self, z3, timeout):
        self.z3 = z3
        self.timeout = timeout
        self.uses = 0
        self.start()

    def start(self):
        self.dead = False
        self.process = subprocess.Popen(z3_command(self.z3), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.send(f"(set-option :timeout {int(self.timeout * 1000)})")
        self.send("(set-logic ALL)")

    def recycle(self):
        self.uses += 1
        if not self.dead and self.uses % Z3_RECYCLE:
            return False
        self.close()
        self.start()
        return True

    def capped(self):
        return f"-memory:{z3_memory_mb()}" in self.process.args

    def send(self, text):
        if self.dead:
            return
        try:
            self.process.stdin.write(text + "\n")
            self.process.stdin.flush()
        except BrokenPipeError:
            self.dead = True

    def answer(self):
        errors = []
        while not self.dead:
            line = self.process.stdout.readline()
            if not line:
                self.dead = True
                break
            line = line.strip()
            if line in ("sat", "unsat", "unknown"):
                return line, "; ".join(errors)
            if line:
                errors.append(line)
        return "unknown", ""

    def values(self, names):
        self.send(f"(get-value ({' '.join(names)}))")
        text = ""
        depth = 0
        while not self.dead:
            line = self.process.stdout.readline()
            if not line:
                self.dead = True
                break
            text += line
            depth += line.count("(") - line.count(")")
            if depth <= 0 and text.strip():
                break
        return dict(re.findall(r"\(([A-Za-z_][\w.]*) (#[xb][0-9a-fA-F]+|true|false)\)", text))

    def prove(self, problem):
        self.recycle()
        self.send("(push 1)")
        self.send("\n".join(problem.script))
        self.send("(check-sat)")
        verdict, errors = self.answer()
        if errors:
            self.send("(pop 1)")
            return "error", errors
        if verdict != "sat":
            self.send("(pop 1)")
            return "vacuous" if verdict == "unsat" else verdict, "no input halts within the bound" if verdict == "unsat" else ""
        self.send(f"(assert {problem.check})")
        self.send("(check-sat)")
        verdict, errors = self.answer()
        model = {}
        if verdict == "sat":
            inputs, shown, _ = problem.shown
            names = [symbol for _, symbol, _ in inputs] + shown + ["pre_trap", "post_trap", "post_halted", "same_memory"]
            model = self.values(names)
        self.send("(pop 1)")
        if errors:
            return "error", errors
        return verdict, model

    def close(self):
        try:
            self.send("(exit)")
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()


def decode(text, ty):
    if text in ("true", "false"):
        return text
    value = int(text[2:], 16) if text.startswith("#x") else int(text[2:], 2)
    width = scalar_width(ty) if ty else 64
    if ty and ty[0] == "int" and ty[2] and value >= 1 << (width - 1):
        value -= 1 << width
    return str(value)


def describe(model, problem):
    inputs, shown, ret_ty = problem.shown
    parts = []
    for label, symbol, ty in inputs:
        if symbol in model:
            parts.append(f"{label} = {decode(model[symbol], ty)}")
    outcomes = []
    for side, trap in (("pre", "pre_trap"), ("post", "post_trap")):
        if side == "post" and model.get("post_halted") == "false":
            outcomes.append("optimized does not halt")
            continue
        label = "unoptimized" if side == "pre" else "optimized"
        if model.get(trap) == "true":
            outcomes.append(f"{label} traps")
        elif f"{side}_ret" in model:
            outcomes.append(f"{label} returns {decode(model[f'{side}_ret'], ret_ty)}")
        else:
            outcomes.append(f"{label} returns")
    if model.get("same_memory") == "false" and model.get("pre_trap") == "false":
        outcomes.append("the memory written differs")
    return f"{', '.join(parts[:12]) or 'no inputs'}: {', '.join(outcomes)}"


def kizu_ir(kizu, source, level):
    command = [str(kizu), "ir"]
    if level:
        command.append(f"--{level}")
    command.append(str(source))
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise Unsupported("does_not_compile", f"{' '.join(command)} failed\n{result.stderr}")
    return result.stdout


@dataclass
class Report:
    proved: list = field(default_factory=list)
    bounded: list = field(default_factory=list)
    refuted: list = field(default_factory=list)
    unknown: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    times: list = field(default_factory=list)

    def extend(self, other):
        self.times.extend(other.times)
        self.proved.extend(other.proved)
        self.bounded.extend(other.bounded)
        self.refuted.extend(other.refuted)
        self.unknown.extend(other.unknown)
        self.skipped.extend(other.skipped)


def check_module(solver, pre_text, post_text, level, steps, names=None, seen=None):
    report = Report()
    pre = parse_module(pre_text)
    post = parse_module(post_text)
    for name in pre.functions:
        if names is not None and name not in names:
            continue
        if seen is not None:
            if (name, level) in seen:
                continue
            seen.add((name, level))
        label = f"{name} (--{level})"
        if name not in post.functions:
            report.skipped.append((label, "dropped", "the optimized IR drops it"))
            continue
        try:
            problem = build(name, pre, post, steps)
        except Unsupported as error:
            report.skipped.append((label, error.reason, error.detail))
            continue
        except RecursionError:
            report.skipped.append((label, "too_large", "nested too deeply"))
            continue
        except (IndexError, KeyError, ValueError, TypeError, AttributeError) as error:
            report.unknown.append((label, f"tv-ssa could not encode it: {type(error).__name__} {error}"))
            continue
        started = time.monotonic()
        verdict, model = solver.prove(problem)
        report.times.append((time.monotonic() - started, label))
        if verdict == "unsat":
            (report.bounded if problem.bounded else report.proved).append(label)
        elif verdict == "sat":
            report.refuted.append((label, describe(model, problem)))
        else:
            report.unknown.append((label, f"{verdict} {model}".strip()))
    return report


def print_report(title, report, steps, verbose):
    print(f"{title}:")
    if verbose:
        for label in report.proved:
            print(f"  PROVED          {label}")
        for label in report.bounded:
            print(f"  PROVED ({steps} steps) {label}")
    for label, detail in report.refuted:
        print(f"  COUNTEREXAMPLE  {label}: {detail}")
    for label, detail in report.unknown:
        print(f"  UNKNOWN         {label}: {detail}")
    if verbose:
        for label, reason, detail in report.skipped:
            print(f"  SKIP:{reason:<16} {label}: {detail}")


def summary(report):
    reasons = {}
    for _, reason, _ in report.skipped:
        key = reason.split(":")[0]
        reasons[key] = reasons.get(key, 0) + 1
    listed = ", ".join(f"{reason}={count}" for reason, count in sorted(reasons.items()))
    proved = len(report.proved) + len(report.bounded)
    return (f"{proved} proved ({len(report.proved)} exact, {len(report.bounded)} bounded), "
            f"{len(report.refuted)} refuted, {len(report.unknown)} unknown, {len(report.skipped)} skipped [{listed}]")


def function_lines(text, name):
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if start is None and (line.startswith(f"fn {name}(") or line.startswith(f"export ") and f" fn {name}(" in line):
            start = index
            continue
        if start is not None and line == "}":
            return lines, start, index
    raise SystemExit(f"tv-ssa: self-test found no function {name}")


def edit_function(text, name, edit):
    lines, start, end = function_lines(text, name)
    body = edit(lines[start:end + 1])
    if body is None:
        raise SystemExit(f"tv-ssa: self-test could not mutate {name}")
    return "\n".join(lines[:start] + body + lines[end + 1:]) + "\n"


def replace_first(pattern, replacement):
    def edit(body):
        for index, line in enumerate(body):
            if re.search(pattern, line):
                body[index] = re.sub(pattern, replacement, line, count=1)
                return body
        return None
    return edit


def drop_first(pattern):
    def edit(body):
        for index, line in enumerate(body):
            if re.search(pattern, line):
                return body[:index] + body[index + 1:]
        return None
    return edit


def trap_on_min_by_minus_one(body):
    for index, line in enumerate(body):
        match = re.search(r"binary\./ (%[^:]+): i64, (%[^:]+): i64", line)
        if match:
            left, right = match.groups()
            extra = [
                "%tv.min: i64 = const -9223372036854775808",
                "%tv.neg: i64 = const -1",
                f"%tv.lmin: bool = binary.== {left}: i64, %tv.min: i64",
                f"%tv.rneg: bool = binary.== {right}: i64, %tv.neg: i64",
                "%tv.both: bool = binary.& %tv.lmin: bool, %tv.rneg: bool",
                "cond_fail %tv.both: bool, overflow()",
            ]
            return body[:index] + [f"  {row}" for row in extra] + body[index:]
    return None


def mask_shift_amount(body):
    for index, line in enumerate(body):
        match = re.search(r"binary\.>> (%[^:]+): u64, (%[^:]+): u64", line)
        if match:
            amount = match.group(2)
            extra = ["%tv.mask: u64 = const 63", f"%tv.amount: u64 = binary.& {amount}: u64, %tv.mask: u64"]
            changed = line.replace(f", {amount}: u64", ", %tv.amount: u64", 1)
            return body[:index] + [f"  {row}" for row in extra] + [changed] + body[index + 1:]
    return None


def spin_on_zero(body):
    header = body[0]
    match = re.search(r"\((%[^:]+): i64", header)
    if not match:
        return None
    param = match.group(1)
    entry = body[1].rstrip(":")
    rest = [line.replace(f"[{entry}, ", "[tv.go, ") for line in body[2:]]
    extra = [
        f"{entry}:",
        "  %tv.zero: i64 = const 0",
        f"  %tv.hit: bool = binary.== {param}: i64, %tv.zero: i64",
        "  branch %tv.hit: bool, tv.spin, tv.go",
        "tv.spin:",
        "  jump tv.spin",
        "tv.go:",
    ]
    return [header] + extra + rest


SELF_TESTS = [
    ("arithmetic: binary.+ becomes binary.-", "clamp_add", replace_first(r"binary\.\+", "binary.-")),
    ("unsound BCE: a reachable bounds check is dropped", "index_at", drop_first(r"cond_fail .*bounds\(")),
    ("u8 to i64 cast sign-extends", "widen_byte", replace_first(r"cast (%[^:]+): u8, i64", r"cast \1: i8, i64")),
    ("i64::MIN / -1 traps", "signed_divide", trap_on_min_by_minus_one),
    ("u64 >> wraps the amount at 63", "shift_right", mask_shift_amount),
    ("x == 0 spins forever", "clamp_add", spin_on_zero),
    ("a store through &var is dropped", "bump_visits", drop_first(r"field\.ref\.set\.")),
    ("a SIMD lane compare loosens < to <=", "lanes_below", replace_first(r"vector\.compare\.<", "vector.compare.<=")),
]


def budget_holds():
    query = Query()
    term = query.declare("budget_seed", "(_ BitVec 64)")
    try:
        for _ in range(64):
            term = f"(bvadd {term} {term})"
            query.bind(term, "(_ BitVec 64)")
    except QueryBudgetExceeded:
        resident = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        megabytes = resident // (1 << 20) if sys.platform == "darwin" else resident // 1024
        return megabytes < 512
    return False


def cleanup_guard_holds(solver, steps):
    instr = parse_instr(
        "%4: i64 = error.try %3: Bad!i64, cleanup call.bump %e: &var i64, %2: i64; call.bump %d: &var i64, %1: i64"
    )
    if len(instr.args) != 1 or not any(text.startswith("cleanup ") for text in instr.detail):
        return False
    ir_text = "\n".join((
        "error Bad { First = 1 }",
        "fn bump(%n: &var i64, %by: i64) -> void {",
        "entry:",
        "  %0: i64 = ref.load %n: &var i64",
        "  %1: i64 = binary.+ %0: i64, %by: i64",
        "  ref.store %n: &var i64, %1: i64",
        "  return",
        "}",
        "fn try_cleanup(%v: Bad!i64, %e: &var i64) -> Bad!i64 {",
        "entry:",
        "  %1: i64 = const 3",
        "  %2: i64 = error.try %v: Bad!i64, cleanup call.bump %e: &var i64, %1: i64",
        "  %3: Bad!i64 = error.ok %2: i64",
        "  return %3: Bad!i64",
        "}",
    ))
    report = check_module(solver, ir_text, ir_text, "opt", steps, names={"try_cleanup"})
    return (
        not report.proved
        and not report.bounded
        and not report.refuted
        and not report.unknown
        and any(reason == "unsupported_op:error.try" for _, reason, _ in report.skipped)
    )


def self_test(solver, kizu, steps):
    if not budget_holds():
        print(f"tv-ssa self-test: a doubling term is not stopped at the {QUERY_BYTES} byte query budget")
        return False
    if not cleanup_guard_holds(solver, steps):
        print("tv-ssa self-test: error.try cleanup annotation bypassed the unsupported guard")
        return False
    source = CORPUS / "cases.kizu"
    pre_text = kizu_ir(kizu, source, None)
    post_text = kizu_ir(kizu, source, "opt")
    caught = 0
    for title, name, edit in SELF_TESTS:
        broken = edit_function(post_text, name, edit)
        report = check_module(solver, pre_text, broken, "opt", steps, names={name})
        hit = [detail for label, detail in report.refuted if label.startswith(f"{name} ")]
        status = "caught" if hit else "MISSED"
        if hit:
            caught += 1
        detail = hit[0] if hit else "; ".join(f"{label}: {reason} {text}" for label, reason, text in report.skipped) or \
            "; ".join(f"{label}: {text}" for label, text in report.unknown) or "proved equivalent"
        print(f"  {status:<7} {title} in {name}: {detail}")
    print(f"tv-ssa self-test: {caught}/{len(SELF_TESTS)} injected bugs caught")
    if not solver.capped():
        print(f"tv-ssa self-test: z3 runs without the {z3_memory_mb()} MB memory cap")
        return False
    return caught == len(SELF_TESTS)


def is_expected_unknown(detail):
    return detail in ("unknown", "unknown {}") or detail.startswith("vacuous")


def main():
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("kizu", type=Path)
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--level", action="append", choices=LEVELS)
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--ci", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--min-proved", type=int)
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()
    levels = args.level or LEVELS
    floor = args.min_proved if args.min_proved is not None else (CI_FLOOR if args.ci else 0)
    kizu = args.kizu.resolve(strict=True)
    z3 = shutil.which("z3")
    if z3 is None:
        print("tv-ssa: z3 is not on PATH", file=sys.stderr)
        return 2
    started = time.monotonic()
    solver = Solver(z3, args.timeout)
    sources = list(args.sources)
    if args.ci:
        sources = CI_SOURCES + sources
    if not sources and not args.self_test:
        sources = CI_SOURCES
    total = Report()
    seen = set()
    for source in sources:
        try:
            pre_text = kizu_ir(kizu, source, None)
            post_texts = [(level, kizu_ir(kizu, source, level)) for level in levels]
        except Unsupported as error:
            if source in CI_SOURCES:
                print(f"tv-ssa: {error.detail}", file=sys.stderr)
                solver.close()
                return 2
            total.skipped.append((str(source), error.reason, error.detail))
            continue
        for level, post_text in post_texts:
            report = check_module(solver, pre_text, post_text, level, args.steps, seen=seen)
            if args.verbose or report.refuted or report.unknown:
                print_report(f"{source} --{level}", report, args.steps, args.verbose)
            total.extend(report)
    hard_fail = False
    timeout_fail = False
    if args.verbose:
        for seconds, label in sorted(total.times, reverse=True)[:15]:
            print(f"  {seconds:6.2f}s {label}")
    if sources:
        print(f"tv-ssa: {summary(total)}")
        proved = len(total.proved) + len(total.bounded)
        hard_unknown = [item for item in total.unknown if not is_expected_unknown(item[1])]
        if total.refuted or hard_unknown or proved < floor:
            hard_fail = True
        if total.unknown and (args.ci or not args.sources) and not hard_fail:
            timeout_fail = True
        if proved < floor:
            print(f"tv-ssa: {proved} proved is below the floor of {floor}")
    if args.self_test:
        if not self_test(solver, kizu, args.steps):
            hard_fail = True
    solver.close()
    print(f"tv-ssa: {time.monotonic() - started:.1f}s")
    if hard_fail:
        return 2
    return 1 if timeout_fail else 0


if __name__ == "__main__":
    sys.exit(main())
