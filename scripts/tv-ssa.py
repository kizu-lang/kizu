#!/usr/bin/env python3

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

DESCRIPTION = (
    "Prove with Z3 that the scalar functions `kizu ir --opt` and `kizu ir --opt=size` print "
    "compute what the unoptimized IR computes, for every input whose execution finishes within the step bound."
)
ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "scripts/tv-ssa/cases.kizu"
SELF_TEST_TARGET = "clamp_add"
INTEGERS = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True), "i64": (64, True), "isize": (64, True),
    "u8": (8, False), "u16": (16, False), "u32": (32, False), "u64": (64, False), "usize": (64, False),
    "bool": (1, False),
}
ARITHMETIC = {"+": "bvadd", "-": "bvsub", "*": "bvmul", "&": "bvand", "|": "bvor", "^": "bvxor"}
SIGNED_COMPARE = {"<": "bvslt", "<=": "bvsle", ">": "bvsgt", ">=": "bvsge"}
UNSIGNED_COMPARE = {"<": "bvult", "<=": "bvule", ">": "bvugt", ">=": "bvuge"}
TYPE_LINE = re.compile(r"^\s*(?:pub\s+)?type\s+(\w+)\s*=\s*(\w+)\s*(?:where\s+(.+?))?\s*;", re.M)
INCOMING = re.compile(r"\[([^,\]]+), (%[^:\]]+): ([^\]]+)\]")
NUMBER = re.compile(r"^-?(0x[0-9a-fA-F_]+|[0-9_]+)$")


class Unsupported(Exception):
    pass


@dataclass
class Scalar:
    width: int
    signed: bool
    ranges: list = field(default_factory=list)


@dataclass
class Instr:
    result: tuple
    op: str
    args: list
    detail: object = None


@dataclass
class Block:
    label: str
    instrs: list
    terminator: tuple


@dataclass
class Function:
    name: str
    params: list
    ret: str
    blocks: list


def literal(text):
    text = text.replace("_", "")
    negative = text.startswith("-")
    digits = text[1:] if negative else text
    value = int(digits, 16) if digits.startswith(("0x", "0X")) else int(digits)
    return -value if negative else value


def parse_bound(text):
    text = text.strip()
    if not NUMBER.match(text):
        raise Unsupported(f"bound `{text}` is not an integer literal")
    return literal(text)


def parse_where(clause):
    ranges = []
    for part in clause.split(" or "):
        part = part.strip()
        if part.startswith("!="):
            ranges.append(("ne", parse_bound(part[2:]), None))
            continue
        if ".." not in part:
            raise Unsupported(f"constraint `{part}` is not an interval")
        low, high = part.split("..", 1)
        inclusive = high.startswith("=")
        high = high[1:] if inclusive else high
        low_value = parse_bound(low) if low.strip() else None
        high_value = parse_bound(high) if high.strip() else None
        if high_value is not None and not inclusive:
            high_value -= 1
        ranges.append(("in", low_value, high_value))
    return ranges


def constrained_types(source):
    found = {}
    for match in TYPE_LINE.finditer(source):
        name, base, clause = match.groups()
        found[name] = (base, clause)
    return found


class Types:
    def __init__(self, source):
        self.declared = constrained_types(source)

    def scalar(self, name):
        name = name.strip()
        if name in INTEGERS:
            width, signed = INTEGERS[name]
            return Scalar(width, signed)
        if name not in self.declared:
            raise Unsupported(f"type `{name}` is not a scalar")
        base, clause = self.declared[name]
        inner = self.scalar(base)
        ranges = list(inner.ranges)
        if clause:
            ranges.append(parse_where(clause))
        return Scalar(inner.width, inner.signed, ranges)


def split_value(text):
    name, _, type_name = text.strip().partition(": ")
    return name.strip(), type_name.strip()


def split_values(text):
    text = text.strip()
    if not text:
        return []
    return [split_value(part) for part in re.split(r", (?=%)", text)]


def parse_instr(line):
    result = None
    body = line
    if line.startswith("%") and " = " in line:
        head, body = line.split(" = ", 1)
        result = split_value(head)
    op, _, rest = body.partition(" ")
    if op == "const":
        return Instr(result, op, [], rest.strip())
    if op == "phi":
        incoming = [(block.strip(), name, type_name.strip()) for block, name, type_name in INCOMING.findall(rest)]
        return Instr(result, op, [], incoming)
    if op == "cast":
        value, _, target = rest.rpartition(", ")
        return Instr(result, op, [split_value(value)], target.strip())
    if op == "cond_fail":
        cond, _, reason = rest.partition(", ")
        return Instr(result, op, [split_value(cond)], reason)
    if op.startswith("call."):
        return Instr(result, "call", split_values(rest), op[len("call."):])
    if op.startswith(("binary.", "unary.")) or op == "id":
        return Instr(result, op, split_values(rest))
    return Instr(result, op, split_values(rest) if rest.startswith("%") else [], rest)


def parse_terminator(line):
    op, _, rest = line.partition(" ")
    if op == "jump":
        return ("jump", rest.strip())
    if op == "branch":
        cond, then_label, else_label = [part.strip() for part in rest.rsplit(", ", 2)]
        return ("branch", split_value(cond), then_label, else_label)
    if op == "return":
        return ("return", split_value(rest))
    if op == "unreachable":
        return ("unreachable",)
    return None


def parse_module(text):
    functions = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.startswith("fn ") or not line.endswith("{"):
            continue
        header = line[3:-1].rstrip()
        open_at = header.find("(")
        close_at = header.rfind(") -> ")
        if open_at < 0 or close_at < open_at:
            continue
        name = header[:open_at]
        params = split_values(header[open_at + 1:close_at])
        ret = header[close_at + len(") -> "):].strip()
        blocks = []
        while index < len(lines) and lines[index] != "}":
            row = lines[index]
            index += 1
            if not row.startswith("  "):
                blocks.append(Block(row.rstrip(":"), [], None))
                continue
            row = row.strip()
            terminator = parse_terminator(row)
            if terminator is not None and blocks:
                blocks[-1].terminator = terminator
            elif blocks:
                blocks[-1].instrs.append(parse_instr(row))
        index += 1
        functions[name] = Function(name, params, ret, blocks)
    return functions


def bits(value, width):
    return f"(_ bv{value % (1 << width)} {width})"


def smt_name(text):
    return "|" + text.replace("|", "_").replace("\\", "_") + "|"


def acyclic(function):
    order = {block.label: position for position, block in enumerate(function.blocks)}
    state = {}

    def visit(label):
        state[label] = 1
        block = function.blocks[order[label]]
        for target in successors(block):
            if target not in order:
                continue
            if state.get(target) == 1:
                return False
            if target not in state and not visit(target):
                return False
        state[label] = 2
        return True

    return not function.blocks or visit(function.blocks[0].label)


def successors(block):
    term = block.terminator
    if term is None:
        return []
    if term[0] == "jump":
        return [term[1]]
    if term[0] == "branch":
        return [term[2], term[3]]
    return []


class Encoder:
    def __init__(self, module, types, prefix, steps):
        self.module = module
        self.types = types
        self.prefix = prefix
        self.steps = steps
        self.encoded = {}
        self.order = []
        self.active = set()

    def fun_name(self, name):
        return smt_name(f"{self.prefix}:{name}")

    def return_width(self, function):
        if function.ret == "void":
            return 1
        return self.types.scalar(function.ret).width

    def encode(self, name):
        if name in self.encoded:
            return self.encoded[name]
        if name in self.active:
            raise Unsupported(f"`{name}` is recursive")
        function = self.module.get(name)
        if function is None:
            raise Unsupported(f"calls `{name}`, which the IR does not define")
        self.active.add(name)
        try:
            text = FunctionEncoder(self, function).define()
        finally:
            self.active.discard(name)
        self.encoded[name] = text
        self.order.append(text)
        return text


class FunctionEncoder:
    def __init__(self, encoder, function):
        self.encoder = encoder
        self.types = encoder.types
        self.function = function
        self.lets = []
        self.counter = 0
        self.block_index = {block.label: position for position, block in enumerate(function.blocks)}
        self.value_types = {}
        for name, type_name in function.params:
            self.value_types[name] = self.types.scalar(type_name)
        for block in function.blocks:
            if block.terminator is None:
                raise Unsupported(f"block {block.label} has no terminator")
            for instr in block.instrs:
                if instr.result is not None:
                    self.value_types[instr.result[0]] = self.scalar_of(instr.result[1])
        self.ret_width = encoder.return_width(function)
        self.pc_width = max(2, len(function.blocks).bit_length() + 1)

    def scalar_of(self, type_name):
        if type_name == "void":
            return Scalar(1, False)
        return self.types.scalar(type_name)

    def fresh(self, expr):
        self.counter += 1
        name = f"t{self.counter}"
        self.lets.append((name, expr))
        return name

    def pc(self, position):
        return bits(position, self.pc_width)

    def define(self):
        params = " ".join(f"({smt_name(name)} (_ BitVec {self.value_types[name].width}))" for name, _ in self.function.params)
        steps = len(self.function.blocks) if acyclic(self.function) else self.encoder.steps
        state = {name: bits(0, scalar.width) for name, scalar in self.value_types.items() if name not in dict(self.function.params)}
        for name, _ in self.function.params:
            state[name] = smt_name(name)
        pc = self.fresh(self.pc(0))
        prev = self.fresh(self.pc(0))
        done = self.fresh("false")
        trap = self.fresh("false")
        stuck = self.fresh("false")
        ret = self.fresh(bits(0, self.ret_width))
        for _ in range(steps):
            pc, prev, done, trap, stuck, ret, state = self.step(pc, prev, done, trap, stuck, ret, state)
        width = self.ret_width + 2
        result = (f"(concat (ite (and {done} (not {stuck})) #b1 #b0) (concat (ite {trap} #b1 #b0) "
                  f"(ite {trap} {bits(0, self.ret_width)} {ret})))")
        body = result
        for name, expr in reversed(self.lets):
            body = f"(let (({name} {expr})) {body})"
        return (self.encoder.fun_name(self.function.name),
                f"(define-fun {self.encoder.fun_name(self.function.name)} ({params}) (_ BitVec {width}) {body})")

    def step(self, pc, prev, done, trap, stuck, ret, state):
        new_state = dict(state)
        next_pc = pc
        next_prev = prev
        next_done = done
        next_trap = trap
        next_stuck = stuck
        next_ret = ret
        for position, block in enumerate(self.function.blocks):
            here = self.fresh(f"(and (not {done}) (= {pc} {self.pc(position)}))")
            local = {}
            traps = []
            incomplete = []
            for instr in block.instrs:
                if instr.op == "phi":
                    value = self.phi(instr, prev, state)
                else:
                    value, fault, unfinished = self.instr(instr, position, state, local)
                    if fault is not None:
                        traps.append(fault)
                    if unfinished is not None:
                        incomplete.append(unfinished)
                if instr.result is not None and value is not None:
                    name = instr.result[0]
                    local[name] = self.fresh(value)
                    new_state[name] = self.fresh(f"(ite {here} {local[name]} {state[name]})")
            fault = self.any(traps)
            unfinished = self.any(incomplete)
            term = block.terminator
            target = self.pc(position)
            returns = False
            value = None
            if term[0] == "jump":
                target = self.target(term[1])
            elif term[0] == "branch":
                cond = self.operand(term[1][0], position, state, local)
                target = f"(ite (= {cond} #b1) {self.target(term[2])} {self.target(term[3])})"
            elif term[0] == "return":
                returns = True
                if term[1][0] != "void":
                    value = self.operand(term[1][0], position, state, local)
            elif term[0] == "unreachable":
                fault = f"(or {fault} true)"
            next_trap = self.fresh(f"(or {next_trap} (and {here} {fault}))")
            next_stuck = self.fresh(f"(or {next_stuck} (and {here} {unfinished}))")
            ends = "true" if returns else fault
            next_done = self.fresh(f"(or {next_done} (and {here} {ends}))")
            if returns and value is not None:
                next_ret = self.fresh(f"(ite {here} {value} {next_ret})")
            if not returns:
                next_pc = self.fresh(f"(ite {here} {target} {next_pc})")
                next_prev = self.fresh(f"(ite {here} {self.pc(position)} {next_prev})")
        return next_pc, next_prev, next_done, next_trap, next_stuck, next_ret, new_state

    def any(self, terms):
        if not terms:
            return "false"
        if len(terms) == 1:
            return terms[0]
        return f"(or {' '.join(terms)})"

    def target(self, label):
        if label not in self.block_index:
            raise Unsupported(f"branches to unknown block {label}")
        return self.pc(self.block_index[label])

    def phi(self, instr, prev, state):
        expr = None
        for block, name, _ in reversed(instr.detail):
            value = self.read(name, state)
            if expr is None:
                expr = value
            else:
                expr = f"(ite (= {prev} {self.target(block)}) {value} {expr})"
        return expr

    def read(self, name, state):
        if name not in state:
            raise Unsupported(f"reads {name}, which has no scalar definition")
        return state[name]

    def operand(self, name, position, state, local):
        if name in local:
            return local[name]
        return self.read(name, state)

    def instr(self, instr, position, state, local):
        op = instr.op
        if instr.result is None and op not in ("cond_fail", "call"):
            raise Unsupported(f"`{op}` has no scalar meaning")
        if op == "const":
            return self.constant(instr), None, None
        if op == "id":
            return self.operand(instr.args[0][0], position, state, local), None, None
        if op == "cast":
            return self.cast(instr, position, state, local), None, None
        if op == "cond_fail":
            cond = self.operand(instr.args[0][0], position, state, local)
            return None, f"(= {cond} #b1)", None
        if op == "call":
            return self.call(instr, position, state, local)
        if op.startswith("unary."):
            return self.unary(instr, position, state, local), None, None
        if op.startswith("binary."):
            return self.binary(instr, position, state, local)
        raise Unsupported(f"`{op}` is outside the scalar subset")

    def constant(self, instr):
        scalar = self.value_types[instr.result[0]]
        text = instr.detail
        if text in ("true", "false"):
            return "#b1" if text == "true" else "#b0"
        if not NUMBER.match(text):
            raise Unsupported(f"constant `{text}` is not an integer")
        return bits(literal(text), scalar.width)

    def cast(self, instr, position, state, local):
        value = self.operand(instr.args[0][0], position, state, local)
        source = self.scalar_of(instr.args[0][1])
        target = self.value_types[instr.result[0]]
        if target.width == source.width:
            return value
        if target.width < source.width:
            return f"((_ extract {target.width - 1} 0) {value})"
        grow = "sign_extend" if source.signed else "zero_extend"
        return f"((_ {grow} {target.width - source.width}) {value})"

    def call(self, instr, position, state, local):
        callee_name = instr.detail
        name, _ = self.encoder.encode(callee_name)
        callee = self.encoder.module[callee_name]
        callee_width = self.encoder.return_width(callee)
        args = " ".join(self.operand(arg[0], position, state, local) for arg in instr.args)
        packed = self.fresh(f"({name} {args})" if args else name)
        top = callee_width + 1
        unfinished = f"(= ((_ extract {top} {top}) {packed}) #b0)"
        fault = f"(= ((_ extract {top - 1} {top - 1}) {packed}) #b1)"
        value = f"((_ extract {callee_width - 1} 0) {packed})"
        return (value if instr.result is not None else None), fault, unfinished

    def unary(self, instr, position, state, local):
        value = self.operand(instr.args[0][0], position, state, local)
        operator = instr.op[len("unary."):]
        if operator == "-":
            return f"(bvneg {value})"
        if operator in ("~", "!"):
            return f"(bvnot {value})"
        raise Unsupported(f"unary `{operator}`")

    def binary(self, instr, position, state, local):
        operator = instr.op[len("binary."):]
        left = self.operand(instr.args[0][0], position, state, local)
        right = self.operand(instr.args[1][0], position, state, local)
        scalar = self.scalar_of(instr.args[0][1])
        width = scalar.width
        if operator in ARITHMETIC:
            return f"({ARITHMETIC[operator]} {left} {right})", None, None
        if operator in ("==", "!="):
            test = f"(= {left} {right})"
            if operator == "!=":
                test = f"(not {test})"
            return f"(ite {test} #b1 #b0)", None, None
        if operator in SIGNED_COMPARE:
            table = SIGNED_COMPARE if scalar.signed else UNSIGNED_COMPARE
            return f"(ite ({table[operator]} {left} {right}) #b1 #b0)", None, None
        if operator in ("/", "%"):
            zero = bits(0, width)
            fault = f"(= {right} {zero})"
            if scalar.signed:
                smallest = bits(1 << (width - 1), width)
                fault = f"(or {fault} (and (= {left} {smallest}) (= {right} {bits(-1, width)})))"
                function = "bvsdiv" if operator == "/" else "bvsrem"
            else:
                function = "bvudiv" if operator == "/" else "bvurem"
            return f"({function} {left} {right})", fault, None
        if operator in ("<<", ">>"):
            return self.shift(operator, left, right, scalar, self.scalar_of(instr.args[1][1]))
        raise Unsupported(f"binary `{operator}`")

    def shift(self, operator, left, right, scalar, amount):
        width = scalar.width
        limit = bits(width, amount.width) if width < (1 << amount.width) else None
        if amount.signed:
            fault = f"(bvslt {right} {bits(0, amount.width)})"
            too_far = f"(bvsge {right} {limit})" if limit else "false"
        else:
            fault = None
            too_far = f"(bvuge {right} {limit})" if limit else "false"
        if amount.width > width:
            moved = f"((_ extract {width - 1} 0) {right})"
        elif amount.width < width:
            moved = f"((_ zero_extend {width - amount.width}) {right})"
        else:
            moved = right
        if operator == "<<":
            return f"(ite {too_far} {bits(0, width)} (bvshl {left} {moved}))", fault, None
        if scalar.signed:
            fill = f"(ite (bvslt {left} {bits(0, width)}) {bits(-1, width)} {bits(0, width)})"
            return f"(ite {too_far} {fill} (bvashr {left} {moved}))", fault, None
        return f"(ite {too_far} {bits(0, width)} (bvlshr {left} {moved}))", fault, None


def range_assumption(name, scalar):
    clauses = []
    for alternatives in scalar.ranges:
        options = []
        for kind, low, high in alternatives:
            compare = SIGNED_COMPARE if scalar.signed else UNSIGNED_COMPARE
            if kind == "ne":
                options.append(f"(not (= {name} {bits(low, scalar.width)}))")
                continue
            parts = []
            if low is not None:
                parts.append(f"({compare['>=']} {name} {bits(low, scalar.width)})")
            if high is not None:
                parts.append(f"({compare['<=']} {name} {bits(high, scalar.width)})")
            options.append(f"(and {' '.join(parts)})" if len(parts) > 1 else (parts[0] if parts else "true"))
        clauses.append(f"(or {' '.join(options)})" if len(options) > 1 else options[0])
    return clauses


def query(name, pre, post, types, steps):
    function = pre[name]
    pre_encoder = Encoder(pre, types, "pre", steps)
    post_encoder = Encoder(post, types, "post", steps * 2 + len(post[name].blocks))
    pre_fun, _ = pre_encoder.encode(name)
    post_fun, _ = post_encoder.encode(name)
    lines = ["(set-logic QF_BV)"]
    lines.extend(text for _, text in pre_encoder.order)
    lines.extend(text for _, text in post_encoder.order)
    inputs = []
    for param, type_name in function.params:
        scalar = types.scalar(type_name)
        symbol = smt_name("in:" + param)
        inputs.append((param, symbol, scalar))
        lines.append(f"(declare-const {symbol} (_ BitVec {scalar.width}))")
        lines.extend(f"(assert {clause})" for clause in range_assumption(symbol, scalar))
    args = " ".join(symbol for _, symbol, _ in inputs)
    width = pre_encoder.return_width(function) + 2
    lines.append(f"(define-fun pre_out () (_ BitVec {width}) {f'({pre_fun} {args})' if args else pre_fun})")
    lines.append(f"(define-fun post_out () (_ BitVec {width}) {f'({post_fun} {args})' if args else post_fun})")
    top = width - 1
    lines.append(f"(assert (= ((_ extract {top} {top}) pre_out) #b1))")
    lines.append(f"(assert (= ((_ extract {top} {top}) post_out) #b1))")
    lines.append("(push 1)")
    lines.append("(assert (not (= pre_out post_out)))")
    lines.append("(check-sat)")
    shown = " ".join([symbol for _, symbol, _ in inputs] + ["pre_out", "post_out"])
    lines.append(f"(get-value ({shown}))")
    lines.append("(pop 1)")
    lines.append("(check-sat)")
    bounded = not (acyclic(function) and acyclic(post[name]))
    return "\n".join(lines) + "\n", inputs, width, bounded


def decode(text, width, signed):
    text = text.strip()
    value = int(text[2:], 16) if text.startswith("#x") else int(text[2:], 2)
    if signed and value >= 1 << (width - 1):
        value -= 1 << width
    return value


def describe_outcome(text, width, ret_signed):
    value = decode(text, width, False)
    if (value >> (width - 2)) & 1:
        return "trap"
    raw = value & ((1 << (width - 2)) - 1)
    if ret_signed and raw >= 1 << (width - 3):
        raw -= 1 << (width - 2)
    return str(raw)


def solve(z3, smt, timeout):
    with tempfile.NamedTemporaryFile("w", suffix=".smt2", delete=False) as handle:
        handle.write(smt)
        path = handle.name
    try:
        result = subprocess.run([z3, "-smt2", f"-T:{timeout}", path], capture_output=True, text=True)
    finally:
        Path(path).unlink()
    lines = [line.strip() for line in result.stdout.strip().splitlines()]
    if len(lines) < 2:
        return "error", (result.stdout + result.stderr).strip()
    if lines[-1] != "sat":
        return "vacuous: no input finishes within the step bound", ""
    return lines[0], "\n".join(lines[1:-1])


def counterexample(model, inputs, width, ret_signed):
    values = dict(re.findall(r"\((\|[^|]*\||\w+) (#[xb][0-9a-fA-F]+)\)", model))
    shown = []
    for param, symbol, scalar in inputs:
        if symbol in values:
            shown.append(f"{param.lstrip('%')} = {decode(values[symbol], scalar.width, scalar.signed)}")
    pre = describe_outcome(values.get("pre_out", "#b0"), width, ret_signed)
    post = describe_outcome(values.get("post_out", "#b0"), width, ret_signed)
    return f"{', '.join(shown) or 'no inputs'}: unoptimized returns {pre}, optimized returns {post}"


def kizu_ir(kizu, source, level):
    command = [str(kizu), "ir"]
    if level:
        command.append(f"--{level}")
    command.append(str(source))
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"tv-ssa: {' '.join(command)} failed\n{result.stderr}")
    return result.stdout


def user_functions(module):
    return [name for name in module if not name.startswith("std::") and "<" not in name]


@dataclass
class Report:
    proved: list = field(default_factory=list)
    bounded: list = field(default_factory=list)
    refuted: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    unknown: list = field(default_factory=list)
    encoded: list = field(default_factory=list)


def check(kizu, z3, source, levels, steps, timeout, mutate=None, emit=None):
    report = Report()
    text = Path(source).read_text()
    types = Types(text)
    pre = parse_module(kizu_ir(kizu, source, None))
    for level in levels:
        post_text = kizu_ir(kizu, source, level)
        if mutate is not None:
            post_text = mutate(post_text)
        post = parse_module(post_text)
        for name in user_functions(pre):
            label = f"{name} (--{level})"
            if name not in post:
                report.skipped.append((label, "the optimized IR drops it"))
                continue
            try:
                smt, inputs, width, bounded = query(name, pre, post, types, steps)
            except Unsupported as error:
                report.skipped.append((label, str(error)))
                continue
            if emit is not None:
                (emit / f"{name.replace('::', '.')}.{level}.smt2").write_text(smt)
            if z3 is None:
                report.encoded.append(label)
                continue
            verdict, model = solve(z3, smt, timeout)
            ret_signed = pre[name].ret in INTEGERS and INTEGERS[pre[name].ret][1]
            if pre[name].ret not in INTEGERS and pre[name].ret != "void":
                ret_signed = types.scalar(pre[name].ret).signed
            if verdict == "unsat":
                (report.bounded if bounded else report.proved).append(label)
            elif verdict == "sat":
                report.refuted.append((label, counterexample(model, inputs, width, ret_signed)))
            else:
                report.unknown.append((label, verdict))
    return report


def print_report(source, report, steps):
    print(f"{source}:")
    for label in report.proved:
        print(f"  PROVED        {label}")
    for label in report.bounded:
        print(f"  PROVED ({steps} steps) {label}")
    for label, detail in report.refuted:
        print(f"  COUNTEREXAMPLE {label}: {detail}")
    for label, detail in report.unknown:
        print(f"  UNKNOWN       {label}: {detail}")
    for label in report.encoded:
        print(f"  ENCODED       {label}")
    for label, reason in report.skipped:
        print(f"  SKIPPED       {label}: {reason}")


def break_first_add(text):
    lines = text.splitlines()
    inside = False
    for index, line in enumerate(lines):
        if line.startswith("fn "):
            inside = line.startswith(f"fn {SELF_TEST_TARGET}(")
        if inside and "binary.+" in line:
            lines[index] = line.replace("binary.+", "binary.-", 1)
            return "\n".join(lines) + "\n"
    raise SystemExit(f"tv-ssa: self-test found no addition in {SELF_TEST_TARGET}")


def self_test(kizu, z3, levels, steps, timeout):
    clean = check(kizu, z3, CORPUS, levels, steps, timeout)
    print_report(CORPUS.relative_to(ROOT), clean, steps)
    broken = check(kizu, z3, CORPUS, levels[:1], steps, timeout, mutate=break_first_add)
    caught = [item for item in broken.refuted if item[0].startswith(f"{SELF_TEST_TARGET} ")]
    print(f"{CORPUS.relative_to(ROOT)} with `binary.+` turned into `binary.-` in optimized {SELF_TEST_TARGET}:")
    for label, detail in caught:
        print(f"  COUNTEREXAMPLE {label}: {detail}")
    proved = len(clean.proved) + len(clean.bounded)
    ok = proved > 0 and not clean.refuted and not clean.unknown and len(caught) == 1
    print(f"tv-ssa self-test: {proved} proved, {len(clean.refuted)} refuted, "
          f"injected bug {'caught' if caught else 'missed'}")
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("kizu", type=Path)
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--level", action="append", choices=["opt", "opt=size"])
    parser.add_argument("--steps", type=int, default=32)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--emit-smt", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    levels = args.level or ["opt", "opt=size"]
    kizu = args.kizu.resolve(strict=True)
    z3 = shutil.which("z3")
    if args.emit_smt is not None:
        args.emit_smt.mkdir(parents=True, exist_ok=True)
    if z3 is None:
        print("tv-ssa: z3 is not on PATH; the IR is parsed and encoded, nothing is proved", file=sys.stderr)
    if args.self_test:
        if z3 is None:
            return 2
        return self_test(kizu, z3, levels, args.steps, args.timeout)
    failed = False
    for source in args.sources or [CORPUS]:
        report = check(kizu, z3, source, levels, args.steps, args.timeout, emit=args.emit_smt)
        print_report(source, report, args.steps)
        failed = failed or bool(report.refuted or report.unknown)
        total = len(report.proved) + len(report.bounded)
        print(f"  {total} proved, {len(report.refuted)} refuted, {len(report.unknown)} unknown, "
              f"{len(report.encoded)} encoded without z3, {len(report.skipped)} skipped")
    if z3 is None:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
