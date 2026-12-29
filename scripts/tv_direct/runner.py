import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from .ssa import tv, ROOT
from . import engine as E
from .engine import Unsupported, bits, and_, or_, not_, ite, eq_, op2, extract, zext, sext
from .obj_reader import parse, IMAGE
from .abstract import DIVIDE, abstract, parse as parse_smt
from .loop_cutpoint import prove_loop
from .arrays import flatten
from .mir_lift import parse_mir, MirLifter, INARG_BASE
from .x86_64_lift import X86Lifter, REGS, FLAGS
from .arm64_lift import Arm64Lifter
from .floats import theory
from .opaque import Opaque, WORLD, WORLD_TYPE

DESCRIPTION = (
    "Prove with Z3 that the Direct backend preserves the optimized SSA of every function: the register-allocated "
    "MIR that `kizu ir --mir` prints and the machine code in the `--emit unit-obj` object return the same values, "
    "write the same memory, trap on the same inputs, and keep the calling convention."
)
CORPUS = ROOT / "scripts/tv-direct"
ABI_CORPUS = CORPUS / "abi_aggregate.kizu"
CI_SOURCES = [ABI_CORPUS, CORPUS / "cases.kizu", CORPUS / "floats.kizu", tv.CORPUS / "slp.kizu"]
CUT_PLAN = [
    (CORPUS / "loops.kizu", [("aarch64-linux", "aarch64-dotprod")], {"sum_i32"}),
    (CORPUS / "loops.kizu", [("x86_64-linux", "baseline")], {"xor_bytes"}),
]
CI_PLAN = [
    (CORPUS / "simd.kizu", [("x86_64-linux", "baseline"), ("x86_64-linux", "x86-64-v3"), ("aarch64-linux", "baseline")]),
    (CORPUS / "simd_wide.kizu", [("x86_64-linux", "x86-64-v3"), ("x86_64-linux", "x86-64-v4")]),
    (CORPUS / "dot.kizu", [("x86_64-linux", "x86-64-v4-vnni"), ("aarch64-linux", "aarch64-dotprod")]),
    (CORPUS / "peephole.kizu", None),
    (CORPUS / "floats.kizu", [("x86_64-linux", "x86-64-v3")]),
]
LEVELS = ["opt", "opt=size"]
CI_FLOOR = 1325
STACK_TOP = (E.TAG_STACK << 56) + 0x10000000
MIR_SP = (E.TAG_STACK << 56) + 0x8000000
RETURN_MARKER = 0x7F00000000000000
SRET_TAG = 0x30
LIMIT_LEN = 1 << 40
DEPLOYMENT_TARGET = "11.0"


@dataclass
class Target:
    triple: str
    short: str
    mir: str
    windows: bool = False
    darwin: bool = False
    cpu: str = "baseline"

    @property
    def arm(self):
        return self.mir == "arm64"

    @property
    def name(self):
        return self.short if self.cpu == "baseline" else f"{self.short}/{TIER_NAMES[self.cpu]}"

    @property
    def vector_bits(self):
        if self.cpu.startswith("x86-64-v4"):
            return 512
        return 256 if self.cpu == "x86-64-v3" else 128


TARGETS = [
    Target("x86_64-unknown-linux-gnu", "x86_64-linux", "amd64"),
    Target("x86_64-w64-windows-gnu", "x86_64-windows", "amd64_windows", windows=True),
    Target("aarch64-unknown-linux-gnu", "aarch64-linux", "arm64"),
    Target("aarch64-apple-darwin", "aarch64-darwin", "arm64", darwin=True),
]
TIER_NAMES = {"x86-64-v3": "v3", "x86-64-v4": "v4", "x86-64-v4-vnni": "v4-vnni", "aarch64-dotprod": "dotprod"}
TIERS = {
    "x86_64-linux": ["x86-64-v3", "x86-64-v4", "x86-64-v4-vnni"],
    "x86_64-windows": ["x86-64-v3", "x86-64-v4"],
    "aarch64-linux": ["aarch64-dotprod"],
    "aarch64-darwin": [],
}


def planned(targets, tiers):
    if tiers is None:
        return targets
    return [replace(target, cpu=cpu) for short, cpu in tiers for target in targets if target.short == short]


def tiered(targets):
    out = []
    for target in targets:
        out.append(target)
        out.extend(replace(target, cpu=cpu) for cpu in TIERS[target.short])
    return out


SAVED_SYSV = ["rbx", "rbp", "r12", "r13", "r14", "r15"]
SAVED_WIN64 = SAVED_SYSV + ["rdi", "rsi"] + [f"xmm{n}" for n in range(6, 16)]
SAVED_ARM = [f"x{n}" for n in range(19, 30)] + [f"v{n}" for n in range(8, 16)]


def arg_regs(target):
    return 4 if target.windows else (8 if target.arm else 6)


def arg_register(target, word):
    if target.mir == "amd64" and word >= 6:
        return 8 if word == 8 else 16 + word - 6
    return word


def mangle(name):
    return "_kz_" + "".join(ch if ch.isalnum() or ch == "_" else f"${ord(ch):02x}" for ch in name)


def run_kizu(kizu, args):
    env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET=DEPLOYMENT_TARGET)
    result = subprocess.run([str(kizu)] + args, capture_output=True, text=True, env=env)
    if result.returncode:
        raise Unsupported("does_not_compile", f"kizu {' '.join(args)} failed\n{result.stderr}")
    return result.stdout


def round_up(value, align):
    return (value + align - 1) // align * align


class Layout:
    def __init__(self, types):
        self.types = types

    def of(self, ty):
        kind = ty[0]
        if kind in ("int", "float"):
            return ty[1] // 8, ty[1] // 8
        if kind == "bool":
            return 1, 1
        if kind == "void":
            return 0, 1
        if kind == "enum":
            count = len(self.types.module.enums[ty[1]])
            width = 8 if ty[1] in self.types.module.errors else 1 if count <= 256 else 2 if count <= 65536 else 4
            return width, width
        if kind == "arr":
            size, align = self.of(ty[2])
            return size * ty[1], align
        if kind == "union":
            sizes = [self.of(sub) for _, sub in self.types.variants(ty[1]) if sub]
            if any(align > 8 for _, align in sizes):
                raise Unsupported("unsupported_abi", "over-aligned union")
            return round_up(8 + max((size for size, _ in sizes), default=0), 8), 8
        if kind == "slice":
            return 16, 8
        if kind == "ref":
            return 8, 8
        if kind == "vec":
            size = ty[1] * ty[2] // 8
            return size, min(size, 16)
        if kind == "struct":
            offset = 0
            align = 1
            for _, offset_, (size, sub_align) in self.fields(ty):
                offset = offset_ + size
                align = max(align, sub_align)
            return round_up(offset, align), align
        if kind == "opt":
            size, align = self.of(ty[1])
            return round_up(round_up(1, align) + size, align), align
        if kind == "err":
            size, align = self.of(ty[2])
            align = max(align, 8)
            return round_up(round_up(8, align) + size, align), align
        raise Unsupported("unsupported_abi", f"layout of {tv.type_text(ty)}")

    def fields(self, ty):
        offset = 0
        out = []
        for name, sub in self.types.fields(ty[1]):
            size, align = self.of(sub)
            offset = round_up(offset, align)
            out.append((sub, offset, (size, align)))
            offset += size
        return out

    def hfa(self, ty):
        if ty[0] == "struct":
            fields = [sub for sub, _, _ in self.fields(ty)]
            if 2 <= len(fields) <= 4 and fields[0][0] == "float" and len(set(fields)) == 1:
                return len(fields)
        return 0

    def word_fields(self, ty):
        if ty[0] != "struct":
            return 0
        fields = self.fields(ty)
        if all(sub[0] in SCALARS and size == 8 for sub, _, (size, _) in fields):
            return len(fields)
        return 0

    def old_return(self, ty):
        size, align = self.of(ty)
        if ty[0] == "struct" and 0 < self.word_fields(ty) <= 3:
            return size < 24 or sum(sub[0] == "float" for sub, _, _ in self.fields(ty)) <= 1
        if ty[0] in ("opt", "err") and align == 8:
            payload = ty[-1]
            return (size == 16 and payload[0] in SCALARS or
                    size == 24 and (payload[0] == "slice" or self.word_fields(payload) == 2))
        return False


SCALARS = {"int", "float", "enum", "bool", "ref"}


@dataclass
class Part:
    kind: str
    size: int
    align: int
    count: int
    first: int = 0

    def describe(self, target, limit):
        pieces = [self.kind, str(self.size), str(self.align)]
        for n in range(self.count):
            index = self.first + n
            if self.kind == "hfa":
                width = self.size // self.count
                pieces.append(f"{n * width}+{width}f{index}")
            else:
                width = 8 if self.kind in ("indirect", "address") else min(8, self.size - 8 * n)
                place = f"r{arg_register(target, index)}" if index < limit else f"s{(index - limit) * 8}"
                pieces.append(f"{8 * n}+{width}{place}")
        return ":".join(pieces)


class Abi:
    def __init__(self, case, target, speed):
        layout = case.layout
        arg_limit = arg_regs(target)
        fp_limit = 4 if target.windows else 8
        self.params = []
        fp = gp = 0
        for ty in case.param_types:
            size, align = layout.of(ty)
            hfa = layout.hfa(ty)
            if ty[0] == "void":
                part = Part("void", size, align, 0)
            elif ty[0] == "ref" and ty[1][0] in ("arr", "union"):
                part = Part("address", size, align, 1)
            elif ty[0] in SCALARS:
                part = Part("scalar", size, align, 1)
            elif ty[0] == "slice":
                part = Part("slice", size, align, 2)
            elif hfa and fp + hfa <= fp_limit:
                part = Part("hfa", size, align, hfa, fp)
                fp += hfa
            else:
                part = Part("indirect", size, align, 1)
            self.params.append(part)
            if part.kind != "hfa":
                gp += part.count
        ty = case.ret_ty
        size, align = layout.of(ty)
        if ty[0] == "void":
            self.result = Part("void", size, align, 0)
        elif ty[0] in SCALARS:
            self.result = Part("scalar", size, align, 1)
        elif ty[0] == "slice":
            self.result = Part("slice", size, align, 2)
        elif layout.hfa(ty):
            self.result = Part("hfa", size, align, layout.hfa(ty))
        elif layout.old_return(ty) or speed and 0 < size <= 32 and ty[0] != "vec":
            self.result = Part("tuple", size, align, (size + 7) // 8)
        else:
            self.result = Part("hidden", size, align, 0)
        self.sret = self.result.kind == "hidden"
        extended = target.mir == "amd64" and len(self.params) >= 4 and not self.sret
        limit = 9 if extended else arg_limit
        legacy = {name for (name, _), ty, part in zip(case.function.params, case.param_types, self.params)
                  if part.kind == "indirect" and layout.word_fields(ty) in (1, 2)}
        projects = any(inst.op.startswith("field.") and inst.args[0][0] in legacy
                       for block in case.function.blocks for inst in block.instrs)
        if projects and gp + sum(part.size // 8 - 1 for (name, _), part in zip(case.function.params, self.params)
                                 if name in legacy) <= (4 if target.windows else 6):
            for (name, _), part in zip(case.function.params, self.params):
                if name in legacy:
                    part.kind, part.count = "tuple", part.size // 8
                    gp += part.count - 1
        first = 0
        for part, ty in zip(self.params, case.param_types):
            if part.kind == "hfa":
                continue
            count = (part.size + 7) // 8
            if (speed and part.kind == "indirect" and 0 < part.size <= 32 and ty[0] != "vec"
                    and gp + count - 1 <= limit):
                part.kind, part.count = "tuple", count
                gp += count - 1
            part.first = first
            first += part.count
        self.limit = max(8, gp) if extended and 6 < gp <= 9 else arg_limit
        self.fp_ret = self.result.count if self.result.kind == "hfa" else 0
        self.gp_ret = 0 if self.fp_ret else self.result.count
        self.metadata = dict(abi=1, eligible=int(speed), gp_limit=self.limit, gp_used=min(gp, self.limit),
                             fp_used=fp, stack_words=max(0, gp - self.limit), sret=8 if self.sret else -1,
                             ret_words=self.gp_ret, ret_fp=self.fp_ret, ext_args=int(self.limit > arg_limit),
                             result=self.result.describe(target, 4),
                             params=",".join(p.describe(target, self.limit) for p in self.params) or "-")

    def check(self, header):
        for key, expected in self.metadata.items():
            if header.get(key) != str(expected):
                raise Unsupported("malformed_mir", f"ABI {key}: expected {expected}, got {header.get(key)}")


@dataclass
class IndirectArg:
    elem: tuple
    value: str
    cell: bool = True
    observable: bool = False


class Placement:
    def __init__(self, shared, layout):
        self.shared = shared
        self.layout = layout
        self.bases = {}

    def indirect_pointer(self, ctx, value, ty):
        tag = 2 + len(self.bases)
        if tag >= SRET_TAG:
            raise Unsupported("too_large", "too many memory regions")
        base = (tag << 56) + 0x10000
        self.bases[f"vec{tag}"] = (tag, base, IndirectArg(ty, value))
        return ctx.tag(bits(base, 64), tag)

    def region_base(self, rid):
        found = self.bases.get(rid)
        if found is None:
            region = self.shared.regions[rid]
            if rid.startswith("lit"):
                raise Unsupported("symbol_data", "a string literal crosses the call boundary")
            tag = 2 + len(self.bases)
            if tag >= SRET_TAG:
                raise Unsupported("too_large", "too many memory regions")
            found = (tag, (tag << 56) + 0x10000, region)
            self.bases[rid] = found
        return found

    def element_size(self, region):
        elem = region.elem
        if elem[0] != "int":
            raise Unsupported("unsupported_abi", f"memory of {tv.type_text(elem)}")
        return elem[1] // 8

    def pointer(self, ctx, value):
        if value[0] == "SL":
            tag, base, region = self.region_base(value[1])
            size = self.element_size(region)
            return ctx.tag(ctx.add(ctx.tag(bits(base, 64), tag), op2("bvmul", value[2], bits(size, 64), 64)), tag)
        if value[0] == "R":
            tag, base, region = self.region_base(value[1])
            if value[3]:
                raise Unsupported("unsupported_abi", "a reference into a field")
            if value[2] is None:
                return ctx.tag(bits(base, 64), tag)
            return ctx.tag(ctx.add(ctx.tag(bits(base, 64), tag),
                                   op2("bvmul", value[2], bits(self.element_size(region), 64), 64)), tag)
        raise Unsupported("unsupported_abi", f"pointer to {value[0]}")

    def pieces(self, ctx, value, ty, offset, guard, out):
        kind = ty[0]
        if kind in ("int", "float"):
            out.append((offset, ty[1] // 8, value, guard))
        elif kind == "bool":
            out.append((offset, 1, ite(value, bits(1, 8), bits(0, 8)), guard))
        elif kind == "slice":
            out.append((offset, 8, self.pointer(ctx, value), guard))
            out.append((offset + 8, 8, value[3], guard))
        elif kind == "ref":
            out.append((offset, 8, self.pointer(ctx, value), guard))
        elif kind == "vec":
            out.append((offset, ty[1] * ty[2] // 8, value, guard))
        elif kind == "enum":
            size, _ = self.layout.of(ty)
            out.append((offset, size, extract(8 * size - 1, 0, value, 64), guard))
        elif kind == "void":
            return out
        elif kind == "arr":
            size, _ = self.layout.of(ty[2])
            values = self.shared.inputs.values
            for i in range(ty[1]):
                leaves = [f"(select {leaf} {bits(i, 64)})" for leaf in value[1]]
                self.pieces(ctx, values.unflatten(leaves, ty[2]), ty[2], offset + i * size, guard, out)
        elif kind == "union":
            out.append((offset, 8, value[1], guard))
            for i, (_, sub) in enumerate(self.layout.types.variants(ty[1])):
                if sub:
                    active = and_(guard, eq_(value[1], bits(i, 64)))
                    self.pieces(ctx, value[2][i], sub, offset + 8, active, out)
        elif kind == "struct":
            for item, (sub, at, _) in zip(value[1], self.layout.fields(ty)):
                self.pieces(ctx, item, sub, offset + at, guard, out)
        elif kind == "opt":
            out.append((offset, 1, ite(value[1], bits(1, 8), bits(0, 8)), guard))
            _, align = self.layout.of(ty[1])
            self.pieces(ctx, value[2], ty[1], offset + round_up(1, align), and_(guard, value[1]), out)
        elif kind == "err":
            out.append((offset, 8, ite(value[1], value[2], bits(0, 64)), guard))
            _, align = self.layout.of(ty[2])
            self.pieces(ctx, value[3], ty[2], offset + round_up(8, max(align, 8)), and_(guard, not_(value[1])), out)
        else:
            raise Unsupported("unsupported_abi", f"{tv.type_text(ty)} in memory")
        return out

    def bytes_of(self, ctx, value, ty):
        size, _ = self.layout.of(ty)
        if size > 4096:
            raise Unsupported("too_large", "aggregate argument larger than 4096 bytes")
        cells = [ctx.fresh("(_ BitVec 8)", "padding") for _ in range(size)]
        for offset, width, term, guard in self.pieces(ctx, value, ty, 0, "true", []):
            for i in range(width):
                byte = extract(8 * i + 7, 8 * i, term, width * 8)
                cells[offset + i] = ctx.bind(ite(guard, byte, cells[offset + i]), "(_ BitVec 8)")
        return cells

    def words(self, ctx, value, ty, part=None):
        kind = ty[0]
        if part and part.kind == "tuple":
            cells = self.bytes_of(ctx, value, ty)
            cells += [bits(0, 8)] * (-len(cells) % 8)
            return [ctx.bind(E.concat(*reversed(cells[i:i + 8]))) for i in range(0, len(cells), 8)]
        if part and part.kind == "hfa":
            return [zext(field, 8 * part.size // part.count, 64) for field in value[1]]
        if part and part.kind == "indirect" and kind != "vec":
            return [self.indirect_pointer(ctx, value, ty)]
        if kind == "int":
            return [(sext if ty[2] else zext)(value, ty[1], 64)]
        if kind == "float":
            return [zext(value, ty[1], 64)]
        if kind == "bool":
            return [ite(value, bits(1, 64), bits(0, 64))]
        if kind == "enum":
            return [value]
        if kind == "slice":
            return [self.pointer(ctx, value), value[3]]
        if kind == "ref":
            return [self.pointer(ctx, value)]
        if kind == "vec":
            if ty[3] == "f":
                raise Unsupported("float_arith", f"{tv.type_text(ty)} parameter")
            return [self.indirect_pointer(ctx, value, ty)]
        if kind == "void":
            return []
        raise Unsupported("unsupported_abi", f"{tv.type_text(ty)} parameter")

    def initial(self, ctx, memory):
        regions = {}
        for rid in list(self.bases):
            tag, base, region = self.bases[rid]
            if isinstance(region, IndirectArg):
                ctx.bounds[tag] = (base, self.layout.of(region.elem)[0])
                cells = {base + i: cell for i, cell in enumerate(self.bytes_of(ctx, region.value, region.elem))}
                regions[tag] = E.Region(tag, E.BytesInit(cells, E.FreshInit(f"pad{tag}_")), writable=False)
                continue
            content = memory[rid]
            if region.cell:
                ctx.bounds[tag] = (base, self.layout.of(region.elem)[0])
                cells = {base + i: cell for i, cell in enumerate(self.bytes_of(ctx, content, region.elem))}
                init = E.BytesInit(cells, E.FreshInit(f"pad{tag}_"))
            else:
                size = self.element_size(region)
                if region.count is not None:
                    ctx.bounds[tag] = (base, region.count * size)
                init = E.ElementInit(base, size, content[0], 8 * size)
            regions[tag] = E.Region(tag, init)
        return regions


class ImageInit(E.Init):
    def __init__(self, obj, islands):
        self.obj = obj
        self.islands = islands
        self.term = None

    def byte(self, ctx, address):
        aligned = address - address % 8
        got = self.obj.got_value(aligned)
        if got is not None:
            return bits(self.obj.read(aligned, 8)[address - aligned], 8)
        raw = self.obj.read(address, 1)
        return bits(raw[0] if raw is not None else 0, 8)

    def array(self, ctx):
        if self.term is None:
            term = f"((as const {E.BYTE_ARRAY}) #x00)"
            for section in self.obj.sections:
                if section.code:
                    continue
                for i, value in enumerate(section.data):
                    if value:
                        term = f"(store {term} {bits(section.base + i, 64)} {bits(value, 8)})"
            for address, raw in self.islands.items():
                for i, value in enumerate(raw):
                    term = f"(store {term} {bits(address + i, 64)} {bits(value, 8)})"
            for name, address in self.obj.got.items():
                for i, value in enumerate(self.obj.read(address, 8)):
                    term = f"(store {term} {bits(address + i, 64)} {bits(value, 8)})"
            self.term = ctx.bind(term, E.BYTE_ARRAY)
        return self.term


def post_bytes(ctx, state, address, size):
    return E.Memory(ctx).load(state, address, size)


class Case:
    def __init__(self, module, name, steps):
        E.SHAPES.clear()
        E.BOUNDED.clear()
        E.COMPARES.clear()
        self.module = module
        self.function = module.functions[name]
        self.shared = tv.Shared(module)
        self.ctx = E.Ctx(self.shared.query)
        self.shared.floats = theory(self.shared.query)
        self.shared.opaque = Opaque(self.shared.query, module, self.shared.types)
        inputs = self.shared.inputs
        self.world = inputs.fresh("(_ BitVec 64)", None, None)
        inputs.regions[WORLD] = tv.Region(WORLD, WORLD_TYPE, True, None, False)
        inputs.memory[WORLD] = self.world
        self.layout = Layout(self.shared.types)
        self.place = Placement(self.shared, self.layout)
        types = self.shared.types
        self.param_types = [types.resolve(t) for _, t in self.function.params]
        self.ret_ty = types.resolve(self.function.ret)
        self.args = [self.shared.inputs.make(ty, param.lstrip("%"))
                     for (param, _), ty in zip(self.function.params, self.param_types)]
        self.memory = dict(self.shared.inputs.memory)
        side = tv.Side(module, "a", steps, self.shared)
        self.pre = side.run_top(self.function, self.args, self.memory)
        self.cyclic = side.cyclic
        for rid, region in self.shared.regions.items():
            if region.observable:
                self.place.region_base(rid)

    def prepare(self, stage, header):
        boundary = any(inst.extern or inst.op == "buffer.as_bytes" for block in self.function.blocks for inst in block.instrs)
        self.abi = Abi(self, stage.target, stage.level == "opt" and not boundary)
        if stage.strict:
            self.abi.check(header)
        self.words = []
        self.fp = []
        for value, ty, part in zip(self.args, self.param_types, self.abi.params):
            group = self.fp if part.kind == "hfa" else self.words
            group.extend(self.place.words(self.ctx, value, ty, part))

    def ret_pieces(self):
        if self.ret_ty[0] == "void":
            return []
        if self.pre.value is None:
            return []
        return self.place.pieces(self.ctx, self.pre.value, self.ret_ty, 0, "true", [])


def layout_ok(header):
    if header.get("is_main") == "1":
        raise Unsupported("unsupported_abi", "main")


SORTED = re.compile(r"^\((?:declare-const|define-fun) (\S+) (?:\(\) )?\(_ BitVec (\d+)\)")
DIVISION = re.compile(r"\(bv([su])(div|rem) ([\w.]+) ([\w.]+)\)")
WIDE_PRODUCT = re.compile(r"\(bvmul \(\(_ zero_extend 64\) ([\w.]+)\) \(\(_ zero_extend 64\) ([\w.]+)\)\)")


def division_lemmas(lines):
    widths = {}
    for line in lines:
        match = SORTED.match(line)
        if match:
            widths[match.group(1)] = int(match.group(2))
    queue = []
    seen = set()
    for line in lines:
        for match in DIVISION.finditer(line):
            sign, _, a, b = match.groups()
            width = widths.get(a)
            if width is None or widths.get(b) != width or (sign, a, b) in seen:
                continue
            seen.add((sign, a, b))
            queue.append((sign, width, a, b))
    lemmas = []
    products = set()
    for line in lines:
        for match in WIDE_PRODUCT.finditer(line):
            if match.group(0) not in products:
                products.add(match.group(0))
                lemmas.append(f"(assert (= ((_ extract 63 0) {match.group(0)}) (bvmul {match.group(1)} {match.group(2)})))")
    while queue:
        sign, width, a, b = queue.pop()
        div = f"(bv{sign}div {a} {b})"
        rem = f"(bv{sign}rem {a} {b})"
        nonzero = f"(not (= {b} {bits(0, width)}))"
        lemmas.append(f"(assert (= {rem} (bvsub {a} (bvmul {div} {b}))))")
        if sign == "s":
            lemmas.append(f"(assert (=> (= {b} {bits(-1, width)}) (and (= {div} (bvneg {a})) (= {rem} {bits(0, width)}))))")
        if width == 64:
            low_a = extract(31, 0, a)
            low_b = extract(31, 0, b)
            small = and_(f"(= {extract(63, 32, a)} #x00000000)", f"(= {extract(63, 32, b)} #x00000000)", nonzero)
            lemmas.append(f"(assert (=> {small} (and (= {div} {zext(f'(bvudiv {low_a} {low_b})', 32, 64)}) "
                          f"(= {rem} {zext(f'(bvurem {low_a} {low_b})', 32, 64)}))))")
            continue
        extend = sext if sign == "s" else zext
        guard = nonzero
        if sign == "s":
            guard = and_(nonzero, not_(and_(f"(= {a} {bits(1 << (width - 1), width)})", f"(= {b} {bits(-1, width)})")))
        for target in (32, 64):
            if target <= width:
                continue
            wide_a = extend(a, width, target)
            wide_b = extend(b, width, target)
            lemmas.append(f"(assert (=> {guard} (= {extend(div, width, target)} (bv{sign}div {wide_a} {wide_b}))))")
            lemmas.append(f"(assert (=> {nonzero} (= {extend(rem, width, target)} (bv{sign}rem {wide_a} {wide_b}))))")
            if (sign, wide_a, wide_b) not in seen:
                seen.add((sign, wide_a, wide_b))
                queue.append((sign, target, wide_a, wide_b))
    return lemmas


def problem(case, post, extra_ok, bounded):
    query = case.shared.query
    pre = case.pre
    query.lines.append(f"(define-fun pre_trap () Bool {pre.trap})")
    query.lines.append(f"(define-fun post_trap () Bool {post.trap})")
    query.lines.append(f"(define-fun pre_halted () Bool {or_(pre.trap, pre.returned)})")
    query.lines.append(f"(define-fun post_halted () Bool {or_(post.trap, post.returned)})")
    query.lines.append(f"(define-fun same_ret () Bool {post.same_ret})")
    query.lines.append(f"(define-fun same_memory () Bool {post.same_memory})")
    query.lines.append(f"(define-fun abi_ok () Bool {and_(*extra_ok)})")
    query.lines.extend(division_lemmas(query.lines))
    for clause in case.shared.inputs.constraints:
        if clause != "true":
            query.lines.append(f"(assert {clause})")
    query.lines.append("(assert pre_halted)")
    check = ("(or (not post_halted) (not (= pre_trap post_trap)) "
             "(and (not pre_trap) (or (not same_ret) (not same_memory))) (and (not post_trap) (not abi_ok)))")
    shown = []
    if post.shown:
        query.lines.append(f"(define-fun pre_ret () (_ BitVec 64) {post.shown[0]})")
        query.lines.append(f"(define-fun post_ret () (_ BitVec 64) {post.shown[1]})")
        shown = ["pre_ret", "post_ret"]
    inputs = list(case.shared.inputs.scalars)
    return tv.Problem(query.lines, check, (inputs, shown, ("int", 64, True, None)), bounded or case.cyclic)


class Feasible:
    def __init__(self, solver, case):
        self.solver = solver
        self.lines = case.shared.query.lines
        self.halted = or_(case.pre.trap, case.pre.returned)
        self.constraints = [c for c in case.shared.inputs.constraints if c != "true"]
        self.sent = None
        self.checks = 0

    def __call__(self, cond):
        if cond == "true" or self.checks >= FEASIBLE_LIMIT:
            return True
        self.checks += 1
        solver = self.solver
        if self.sent is None:
            solver.fresh(FEASIBLE_RLIMIT)
            self.sent = 0
        if self.sent < len(self.lines):
            solver.send("\n".join(self.lines[self.sent:]))
            self.sent = len(self.lines)
        solver.send("(push 1)")
        for clause in self.constraints:
            solver.send(f"(assert {clause})")
        solver.send(f"(assert {self.halted})")
        solver.send(f"(assert {cond})")
        solver.send(check_command(self.lines))
        verdict, _ = solver.answer()
        solver.send("(pop 1)")
        return verdict != "unsat"


def guard_vector_loops(machine, program, lifter, feasible):
    guarded = set(program.loops())
    if guarded and feasible is not None:
        machine.guard = feasible
        machine.guarded[id(program)] = guarded


class PostResult:
    def __init__(self, returned, trap, same_ret, same_memory, shown):
        self.returned = returned
        self.trap = trap
        self.same_ret = same_ret
        self.same_memory = same_memory
        self.shown = shown


def compare_memory(case, ctx, state, path_ok):
    terms = []
    world = case.pre.memory.get(WORLD) if case.pre.memory is not None else None
    if world is not None and WORLD in state.regs:
        terms.append(eq_(state.regs[WORLD], world))
    place = case.place
    for rid, (tag, base, region) in place.bases.items():
        if not region.observable:
            continue
        before = case.memory[rid]
        after = case.pre.memory.get(rid)
        post_region = state.mem.get(tag)
        if after == before and post_region is not None and not post_region.touched:
            continue
        if region.cell:
            for offset, size, term, guard in place.pieces(ctx, after, region.elem, 0, "true", []):
                value, _ = post_bytes(ctx, state, bits(base + offset, 64), size)
                terms.append(or_(not_(guard), eq_(value, term)))
        else:
            size = place.element_size(region)
            probe = ctx.fresh("(_ BitVec 64)", "k")
            query = case.shared.query
            query.lines.append(f"(assert (bvult {probe} {bits(LIMIT_LEN, 64)}))")
            if post_region is not None and post_region.elements is not None:
                value = f"(select {post_region.elements} {probe})"
            else:
                address = ctx.tag(ctx.bind(op2("bvadd", bits(base, 64), op2("bvmul", probe, bits(size, 64), 64), 64)), tag)
                value, _ = post_bytes(ctx, state, address, size)
            terms.append(eq_(value, f"(select {after[0]} {probe})"))
    return and_(*terms)


def compare_return(case, ctx, state, words, sret):
    pieces = case.ret_pieces()
    terms = []
    shown = None
    if case.ret_ty[0] == "void":
        return "true", None
    if words is not None and len(words) == 1 and case.ret_ty[0] in ("int", "bool", "enum"):
        expected = case.place.words(ctx, case.pre.value, case.ret_ty)[0]
        return eq_(words[0], expected), (expected, words[0])
    if words is not None and len(words) == 1 and case.ret_ty[0] == "float":
        width = case.ret_ty[1]
        expected = zext(case.pre.value, width, 64)
        got = zext(extract(width - 1, 0, words[0], 64), width, 64)
        return eq_(got, expected), (expected, got)
    if words is not None:
        width = case.abi.result.size * 8
        total = len(words) * 64
        if case.abi.fp_ret:
            lane = width // case.abi.fp_ret
            words = [extract(lane - 1, 0, register, 64) for register in words]
            total = width
        if total < width:
            raise Unsupported("malformed_mir", "return larger than its registers")
        raw = E.concat(*reversed(words))
        if width < total:
            terms.append(eq_(extract(total - 1, width, raw, total), bits(0, total - width)))
        for offset, size, term, guard in pieces:
            value = extract(8 * (offset + size) - 1, 8 * offset, raw, total)
            terms.append(or_(not_(guard), eq_(value, term)))
        return and_(*terms), shown
    for offset in (-8, case.abi.result.size):
        at = ctx.tag(bits(sret + offset, 64), SRET_TAG)
        value, _ = post_bytes(ctx, state, at, 8)
        terms.append(eq_(value, bits(0xCFEAD04758B72139, 64)))
    for offset, size, term, guard in pieces:
        value, _ = post_bytes(ctx, state, ctx.tag(bits(sret + offset, 64), SRET_TAG), size)
        terms.append(or_(not_(guard), eq_(value, term)))
    return and_(*terms), shown


def result_region(ctx, base, size):
    ctx.bounds[SRET_TAG] = (base, size)
    cells = {base + at + i: bits((0xCFEAD04758B72139 >> (8 * i)) & 255, 8)
             for at in (-8, size) for i in range(8)}
    return E.Region(SRET_TAG, E.BytesInit(cells, E.FreshInit("sret")))


def return_words(case):
    if case.ret_ty[0] == "vec" and case.ret_ty[3] == "f":
        raise Unsupported("float_arith", f"{tv.type_text(case.ret_ty)} result")
    return case.abi.gp_ret + case.abi.fp_ret, case.abi.sret


class MirStage:
    layer = "mir"
    solver = None

    def feasible(self, case):
        return Feasible(self.solver, case) if self.solver is not None else None

    def __init__(self, target, text, level="opt", strict=False):
        self.target = target
        self.level = level
        self.strict = strict
        self.functions = parse_mir(text)

    def has(self, name):
        return mangle(name) in self.functions

    def header(self, name):
        return self.functions[mangle(name)].header

    def setup(self, case, name):
        target = self.target
        function = self.functions[mangle(name)]
        header = function.header
        layout_ok(header)
        ctx = case.ctx
        lifter = MirLifter(self.functions, target.mir)
        lifter.opaque = case.shared.opaque
        regs = {f"r{n}": ctx.fresh("(_ BitVec 64)", f"r{n}_") for n in range(31)}
        regs["sp"] = bits(MIR_SP, 64)
        stack = {}
        case.prepare(self, header)
        count = case.abi.limit
        for index, word in enumerate(case.fp):
            regs[f"fa{index}"] = word
        for index, word in enumerate(case.words):
            if index < count:
                regs[f"r{arg_register(target, index)}"] = word
            else:
                at = INARG_BASE + 8 * (index - count)
                for i in range(8):
                    stack[at + i] = extract(8 * i + 7, 8 * i, word)
        nwords, sret = return_words(case)
        mem = case.place.initial(ctx, case.memory)
        mem[E.TAG_STACK] = E.Region(E.TAG_STACK, E.BytesInit(stack, E.FreshInit("stk")))
        sret_base = (SRET_TAG << 56) + 0x1000
        if sret:
            regs["r8"] = bits(sret_base, 64)
            mem[SRET_TAG] = result_region(ctx, sret_base, case.abi.result.size)
        flags = {flag: ctx.fresh("Bool", f"{flag}_") for flag in ("N", "Z", "C", "V")}
        regs[WORLD] = case.world
        state = E.State(regs, flags, mem)
        program = lifter.program(mangle(name))
        return SimpleNamespace(lifter=lifter, program=program, function=function, state=state, nwords=nwords,
                               fp=case.abi.fp_ret, sret=sret, sret_base=sret_base)

    def cut_state(self, case, setup):
        ctx = case.ctx
        regs = {f"r{n}": ctx.fresh("(_ BitVec 64)", f"r{n}_") for n in range(31)}
        regs["sp"] = bits(MIR_SP, 64)
        if setup.sret:
            regs["r8"] = bits(setup.sret_base, 64)
        mem = case.place.initial(ctx, case.memory)
        mem[E.TAG_STACK] = E.Region(E.TAG_STACK, E.FreshInit("stk"))
        if setup.sret:
            mem[SRET_TAG] = result_region(ctx, setup.sret_base, case.abi.result.size)
        flags = {flag: ctx.fresh("Bool", f"{flag}_") for flag in ("N", "Z", "C", "V")}
        return E.State(regs, flags, mem)

    def returned_words(self, setup, final):
        if setup.sret:
            return None
        prefix = "fa" if setup.fp else "r"
        return [final.regs[f"{prefix}{i}"] for i in range(setup.nwords)]

    def check(self, case, name, steps):
        ctx = case.ctx
        setup = self.setup(case, name)
        lifter, program, function, state = setup.lifter, setup.program, setup.function, setup.state
        nwords, sret, sret_base = setup.nwords, setup.sret, setup.sret_base
        machine = E.Machine(ctx, lifter, 4 * steps + 2 * len(function.blocks) + 2)
        guard_vector_loops(machine, program, lifter, self.feasible(case))
        outcome = machine.run(program, state)
        final = outcome.state if outcome.state is not None else state
        words = self.returned_words(setup, final)
        same_ret, shown = compare_return(case, ctx, final, words, sret_base)
        same_memory = compare_memory(case, ctx, final, "true")
        post = PostResult(outcome.returned, outcome.trap, same_ret, same_memory, shown)
        return post, [not_(b) for b in machine.bad], machine.cyclic


class ObjStage:
    layer = "obj"
    solver = None

    def feasible(self, case):
        return Feasible(self.solver, case) if self.solver is not None else None

    def __init__(self, target, obj, mir):
        self.target = target
        self.obj = obj
        self.mir = mir

    def has(self, name):
        return mangle(name).lstrip("_") in self.obj.functions and self.mir.has(name)

    def lifter(self):
        if self.target.arm:
            return Arm64Lifter(self.obj, self.target.darwin)
        return X86Lifter(self.obj, self.target.windows, self.target.vector_bits)

    def check(self, case, name, steps):
        target = self.target
        header = self.mir.header(name)
        layout_ok(header)
        ctx = case.ctx
        lifter = self.lifter()
        lifter.opaque = case.shared.opaque
        function = self.obj.functions[mangle(name).lstrip("_")]
        program = lifter.program(function)
        case.prepare(self.mir, header)
        count = case.abi.limit
        stack_args = lifter.stack_arguments(STACK_TOP)
        if target.arm:
            sp0 = STACK_TOP
            names = [f"x{n}" for n in range(31)]
            vectors = [f"v{n}" for n in range(32)]
            flag_names = ("N", "Z", "C", "V")
            saved = SAVED_ARM
        else:
            sp0 = STACK_TOP - 8
            names = list(REGS)
            vectors = [f"xmm{n}" for n in range(32 if target.vector_bits == 512 else 16)]
            flag_names = FLAGS
            saved = SAVED_WIN64 if target.windows else SAVED_SYSV
        regs = {}
        for reg in names:
            if reg != "rsp":
                regs[reg] = ctx.fresh("(_ BitVec 64)", f"{reg}_")
        for reg in vectors:
            regs[reg] = ctx.fresh(lifter.sort(reg), f"{reg}_")
        regs["sp" if target.arm else "rsp"] = bits(sp0, 64)
        stack = {}
        for index, word in enumerate(case.fp):
            regs[vectors[index]] = zext(word, 64, 128 if target.arm else target.vector_bits)
        stack_words = 0
        for index, word in enumerate(case.words):
            if index < count:
                regs[lifter.gp_argument(index)] = word
            else:
                at = stack_args + 8 * (index - count)
                stack_words += 1
                for i in range(8):
                    stack[at + i] = extract(8 * i + 7, 8 * i, word)
        if target.arm:
            regs["x30"] = bits(RETURN_MARKER, 64)
        else:
            for i in range(8):
                stack[sp0 + i] = bits((RETURN_MARKER >> (8 * i)) & 0xff, 8)
        top = stack_args + 8 * stack_words
        if target.windows:
            top = max(top, sp0 + 40)
        lifter.frame = SimpleNamespace(sp0=sp0, top=top, redzone=0 if (target.arm or target.windows) else 128)
        nwords, sret = return_words(case)
        mem = case.place.initial(ctx, case.memory)
        mem[E.TAG_STACK] = E.Region(E.TAG_STACK, E.BytesInit(stack, E.FreshInit("stk")))
        mem[IMAGE >> 56] = E.Region(IMAGE >> 56, ImageInit(self.obj, lifter.islands), writable=False)
        sret_base = (SRET_TAG << 56) + 0x1000
        if sret:
            regs[lifter.sret_register] = bits(sret_base, 64)
            mem[SRET_TAG] = result_region(ctx, sret_base, case.abi.result.size)
        regs[WORLD] = case.world
        initial = dict(regs)
        flags = {name: ctx.fresh("Bool", f"{name}_") for name in flag_names}
        if not target.arm:
            flags["YD"] = "false"
        state = E.State(regs, flags, mem)
        machine = E.Machine(ctx, lifter, 4 * steps + 2 * len(program.blocks) + 2)
        machine.returns_to.append(RETURN_MARKER)
        guard_vector_loops(machine, program, lifter, self.feasible(case))
        outcome = machine.run(program, state)
        final = outcome.state if outcome.state is not None else state
        ok = [not_(b) for b in machine.bad]
        if outcome.state is not None:
            for reg in saved:
                if reg.startswith("v"):
                    ok.append(eq_(extract(63, 0, final.regs[reg]), extract(63, 0, initial[reg])))
                elif reg.startswith("xmm"):
                    width = target.vector_bits
                    ok.append(eq_(extract(127, 0, final.regs[reg], width), extract(127, 0, initial[reg], width)))
                else:
                    ok.append(eq_(final.regs[reg], initial[reg]))
            sp_name = "sp" if target.arm else "rsp"
            expected_sp = sp0 if target.arm else sp0 + 8
            ok.append(eq_(final.regs[sp_name], bits(expected_sp, 64)))
        words = None
        if case.abi.fp_ret:
            width = 128 if target.arm else target.vector_bits
            words = [extract(63, 0, final.regs[vectors[i]], width) for i in range(nwords)]
        elif not sret:
            names = lifter.return_registers(header.get("c_return") == "1")
            words = [final.regs[names[i]] for i in range(nwords)]
        same_ret, shown = compare_return(case, ctx, final, words, sret_base)
        same_memory = compare_memory(case, ctx, final, "true")
        post = PostResult(outcome.returned, outcome.trap, same_ret, same_memory, shown)
        return post, ok, machine.cyclic


def describe(model, problem, layer):
    inputs, shown, _ = problem.shown
    parts = []
    for label, symbol, ty in inputs:
        if symbol in model:
            parts.append(f"{label} = {tv.decode(model[symbol], ty)}")
    outcomes = []
    for side, trap, title in (("pre", "pre_trap", "SSA"), ("post", "post_trap", layer)):
        if side == "post" and model.get("post_halted") == "false":
            outcomes.append(f"{title} does not halt")
            continue
        if model.get(trap) == "true":
            outcomes.append(f"{title} traps")
        elif f"{side}_ret" in model:
            outcomes.append(f"{title} returns {tv.decode(model[f'{side}_ret'], ('int', 64, True, None))}")
        else:
            outcomes.append(f"{title} returns")
    if model.get("same_memory") == "false" and model.get("pre_trap") == "false":
        outcomes.append("the memory written differs")
    if model.get("abi_ok") == "false" and model.get("post_trap") == "false":
        outcomes.append("the calling convention breaks")
    return f"{', '.join(parts[:12]) or 'no inputs'}: {', '.join(outcomes)}"


def prove_function(module, stage, name, steps):
    case = Case(module, name, steps)
    post, ok, cyclic = stage.check(case, name, steps)
    return problem(case, post, ok, cyclic)


def check_stage(solver, ssa_text, stage, steps, label, names=None):
    report = tv.Report()
    module = tv.parse_module(ssa_text)
    for name in module.functions:
        if names is not None and name not in names:
            continue
        title = f"{name} [{label}]"
        stage.solver = solver
        if not stage.has(name):
            report.skipped.append((title, "dropped", "the backend does not emit it"))
            continue
        try:
            problem = prove_function(module, stage, name, steps)
        except Unsupported as error:
            report.skipped.append((title, error.reason, error.detail))
            continue
        except RecursionError:
            report.skipped.append((title, "too_large", "nested too deeply"))
            continue
        started = time.monotonic()
        verdict, model = prove(solver, problem)
        report.times.append((time.monotonic() - started, title))
        if verdict == "unsat":
            (report.bounded if problem.bounded else report.proved).append(title)
        elif verdict == "sat":
            report.refuted.append((title, describe(model, problem, stage.layer)))
        else:
            report.unknown.append((title, f"{verdict} {model}".strip()))
    return report


class Solver(tv.Solver):
    def __init__(self, z3, timeout):
        super().__init__(z3, timeout)
        self.cache = {}

    def fresh(self, rlimit=0):
        self.recycle()
        self.send("(reset)")
        self.send(f"(set-option :timeout {int(self.timeout * 1000)})")
        self.send(f"(set-option :rlimit {rlimit})")
        self.send("(set-logic ALL)")


ABSTRACT_RLIMIT = 5_000_000
QFBV_RLIMIT = 1_000_000
PRODUCT_ABSTRACT_ASSERT_LIMIT = 128
FEASIBLE_RLIMIT = 1_000_000
FEASIBLE_LIMIT = 64
DECLARED = re.compile(r"^\((?:declare-const|define-fun) (\S+) ", re.M)
BLAST_TACTIC = "(then simplify propagate-values solve-eqs ackermannize_bv bit-blast sat)"
BIT_BLAST = f"(check-sat-using {BLAST_TACTIC})"
UNINTERPRETED = ("(declare-fun fp_", "(declare-fun opaque_")
PORTFOLIO = f"(check-sat-using (or-else (try-for qfbv 200) {BLAST_TACTIC}))"


def check_command(script):
    if any("Array" in line or line.startswith(UNINTERPRETED) for line in script):
        return "(check-sat)"
    if any(nonlinear(line) for line in script):
        return PORTFOLIO
    return BIT_BLAST


def nonlinear(line):
    at = line.find("(bvmul ")
    while at >= 0:
        args = []
        i = at + 7
        while len(args) < 2 and i < len(line):
            if line[i] == " ":
                i += 1
                continue
            start = i
            depth = 0
            while i < len(line):
                if line[i] == "(":
                    depth += 1
                elif line[i] == ")":
                    if depth == 0:
                        break
                    depth -= 1
                elif line[i] == " " and depth == 0:
                    break
                i += 1
                if depth == 0 and line[start] == "(":
                    break
            args.append(line[start:i])
        if len(args) == 2 and not any(arg.startswith("(_ bv") or arg.startswith("#") for arg in args):
            return True
        at = line.find("(bvmul ", at + 7)
    return False


def prove(solver, problem):
    key = hashlib.sha256(("\n".join(problem.script) + problem.check).encode()).hexdigest()
    found = solver.cache.get(key)
    if found is None:
        flat = flatten(problem.script, problem.check)
        if flat is not None:
            problem = replace(problem, script=flat[0], check=flat[1])
        found = prove_uncached(solver, problem)
        solver.cache[key] = found
    return found


def split_sum_return(script, check):
    equality = next((line for line in script if line.startswith("(define-fun same_ret () Bool (= ")), None)
    if not equality or "(not same_ret)" not in check:
        return None
    sums = {}
    for line in script:
        if line.startswith("(define-fun ") and "(bvadd " in line:
            definition = parse_smt(line)[0]
            body = definition[-1]
            if body[0] == "bvadd" and len(body) == 3:
                sums[definition[1]] = body

    def terms(root):
        pending = [root]
        result = []
        while pending:
            part = pending.pop()
            node = sums.get(part) if isinstance(part, str) else part
            if node and node[0] == "bvadd" and len(node) == 3:
                pending.extend(node[1:])
                if len(result) + len(pending) > 16:
                    return []
            elif isinstance(part, str):
                result.append(part)
            else:
                return []
        return result

    left, right = map(terms, parse_smt(equality)[0][-1][1:])
    if len(left) < 3 or len(left) != len(right):
        return None
    stronger = and_(*(eq_(a, b) for a, b in zip(left, right)))
    return check.replace("(not same_ret)", not_(stronger))


def prove_uncached(solver, problem):
    command = check_command(problem.script)
    if command == BIT_BLAST and not problem.bounded:
        stronger = split_sum_return(problem.script, problem.check)
        if stronger is not None:
            verdict, errors = run_concrete(solver, problem.script, stronger)
            if verdict == "unsat" and not errors:
                return "unsat", {}
    products = command == PORTFOLIO
    divides = any(head in line for line in problem.script for head in DIVIDE)
    abstracted = abstract(problem.script, problem.check) if divides or products else None
    if abstracted is not None and not divides and len(abstracted[0]) - len(problem.script) > PRODUCT_ABSTRACT_ASSERT_LIMIT:
        abstracted = None
    if abstracted is not None and check_command(abstracted[0]) != PORTFOLIO:
        script, check = abstracted
        solver.fresh(ABSTRACT_RLIMIT)
        solver.send("\n".join(script))
        solver.send(f"(assert {check})")
        solver.send(f"(check-sat-using {BLAST_TACTIC})")
        verdict, errors = solver.answer()
        if verdict == "unsat" and not errors:
            if not problem.bounded:
                return "unsat", {}
            return prove_concrete(solver, problem, vacuity_only=True)
    return prove_concrete(solver, problem)


def run_concrete(solver, script, assertion=None):
    cmd = check_command(script)
    if cmd == PORTFOLIO:
        solver.fresh(QFBV_RLIMIT)
        solver.send("\n".join(script))
        if assertion is not None:
            solver.send(f"(assert {assertion})")
        solver.send("(check-sat-using qfbv)")
        verdict, errors = solver.answer()
        if verdict in ("sat", "unsat") and not errors:
            return verdict, errors
        cmd = BIT_BLAST
    solver.fresh()
    solver.send("\n".join(script))
    if assertion is not None:
        solver.send(f"(assert {assertion})")
    solver.send(cmd)
    return solver.answer()


def prove_concrete(solver, problem, vacuity_only=False):
    if problem.bounded:
        verdict, errors = run_concrete(solver, problem.script)
        if errors:
            return "error", errors
        if verdict != "sat":
            return ("vacuous" if verdict == "unsat" else verdict), ""
        if vacuity_only:
            return "unsat", {}
    verdict, errors = run_concrete(solver, problem.script, problem.check)
    model = {}
    if verdict == "sat":
        inputs, shown, _ = problem.shown
        declared = set(DECLARED.findall("\n".join(problem.script)))
        names = [symbol for _, symbol, _ in inputs if symbol in declared] + shown + \
            ["pre_trap", "post_trap", "post_halted", "same_memory", "abi_ok"]
        model = solver.values(names)
    if errors:
        return "error", errors
    return verdict, model


class Build:
    def __init__(self, kizu, workdir):
        self.kizu = kizu
        self.workdir = Path(workdir)
        self.cache = {}

    def ssa(self, source, level, target):
        return self.memo(("ssa", source, level, target.triple),
                         lambda: run_kizu(self.kizu, ["ir", f"--{level}", "--triple", target.triple, str(source)]))

    def mir(self, source, level, target):
        return self.memo(("mir", source, level, target.triple, target.cpu),
                         lambda: run_kizu(self.kizu, ["ir", "--mir", f"--{level}", "--triple", target.triple,
                                                      "--cpu", target.cpu, str(source)]))

    def obj(self, source, level, target):
        def build():
            out = self.workdir / f"{Path(source).stem}-{level.replace('=', '_')}-{target.name.replace('/', '-')}.o"
            run_kizu(self.kizu, ["build", "--target", "native", f"--{level}", "--triple", target.triple,
                                 "--cpu", target.cpu,
                                 "--emit", "unit-obj", "-o", str(out), str(source)])
            return out.read_bytes()
        return self.memo(("obj", source, level, target.triple, target.cpu), build)

    def memo(self, key, make):
        found = self.cache.get(key)
        if found is None:
            found = make()
            self.cache[key] = found
        return found


def stages(build, source, level, target, layers):
    mir = MirStage(target, build.mir(source, level, target), level, Path(source).resolve() == ABI_CORPUS)
    out = []
    if "mir" in layers:
        out.append(mir)
    if "obj" in layers:
        out.append(ObjStage(target, parse(build.obj(source, level, target)), mir))
    return out


def run_source(solver, build, source, levels, targets, layers, steps, totals, verbose, cut=None, cuts=None,
               checks=True):
    expected = None
    exact_abi = 0
    if Path(source).resolve() == ABI_CORPUS:
        expected = set(re.findall(r"^(?:pub )?fn (\w+)\(", ABI_CORPUS.read_text(), re.M))
    for level in levels:
        for target in targets:
            ssa_text = build.ssa(source, level, target)
            for stage in stages(build, source, level, target, layers):
                key = (target.name, stage.layer)
                if checks:
                    report = check_stage(solver, ssa_text, stage, steps, f"{target.name}/{stage.layer} --{level}")
                    if expected is not None:
                        missing = expected - {title.split()[0] for title in report.proved}
                        if (not expected or missing or report.bounded or report.refuted or report.unknown
                                or report.skipped):
                            tv.print_report(str(source), report, steps, True)
                            detail = ", ".join(sorted(missing)) or tv.summary(report)
                            raise Unsupported("malformed_mir", f"{target.name}/{stage.layer} --{level}: "
                                              f"aggregate ABI proof failure: {detail}")
                        exact_abi += len(report.proved)
                    if verbose or report.refuted or report.unknown:
                        tv.print_report(f"{source} {target.name}/{stage.layer} --{level}", report, steps, verbose)
                    totals.setdefault(key, tv.Report()).extend(report)
                if cut is not None and stage.layer == "mir":
                    found = check_cutpoints(solver, ssa_text, stage, steps, f"{target.name}/mir --{level}",
                                            None if cut == "all" else cut)
                    for title, detail in found.failed:
                        print(f"  CUT-FAIL  {title}: {detail}")
                    record = cuts.setdefault(target.name, SimpleNamespace(proved=[], failed=[], skipped=[], steps=set()))
                    record.proved += found.proved
                    record.failed += found.failed
                    record.skipped += found.skipped
                    record.steps |= found.steps
    return exact_abi


def check_cutpoints(solver, ssa_text, stage, steps, label, names):
    found = SimpleNamespace(proved=[], failed=[], skipped=[], steps=set())
    module = tv.parse_module(ssa_text)
    for name in module.functions:
        if names is not None and name not in names:
            continue
        if not stage.has(name):
            continue
        title = f"{name} [{label}]"
        stage.solver = solver
        try:
            failures, counts = prove_loop(solver, Case(module, name, steps), stage, name)
        except Unsupported as error:
            if error.reason != "no_loop":
                found.skipped.append((title, error.reason, error.detail))
            continue
        if failures:
            found.failed.append((title, "; ".join(failures)))
        else:
            found.proved.append(title)
            found.steps |= set(counts)
    return found


def is_expected_unknown(detail):
    return detail in ("unknown", "unknown {}") or detail.startswith("vacuous")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tv-direct", description=DESCRIPTION)
    parser.add_argument("kizu", type=Path)
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--level", action="append", choices=LEVELS)
    parser.add_argument("--triple", action="append", choices=[t.triple for t in TARGETS])
    parser.add_argument("--layer", action="append", choices=["mir", "obj"])
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--ci", action="store_true")
    parser.add_argument("--cutpoints", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--min-proved", type=int)
    parser.add_argument("--all-tiers", action="store_true")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)
    levels = args.level or (["opt"] if args.ci else LEVELS)
    targets = [t for t in TARGETS if not args.triple or t.triple in args.triple]
    layers = args.layer or ["mir", "obj"]
    floor = args.min_proved if args.min_proved is not None else (CI_FLOOR if args.ci else 0)
    kizu = args.kizu.resolve(strict=True)
    z3 = shutil.which("z3")
    if z3 is None:
        print("tv-direct: z3 is not on PATH", file=sys.stderr)
        return 2
    started = time.monotonic()
    solver = Solver(z3, args.timeout)
    sources = list(args.sources)
    if args.ci or (not sources and not args.self_test):
        sources = CI_SOURCES + sources
    hard_fail = False
    with tempfile.TemporaryDirectory(prefix="tv-direct-") as workdir:
        build = Build(kizu, workdir)
        totals = {}
        cuts = {}
        plan = [(source, tiered(targets) if args.all_tiers else targets, layers,
                 "all" if args.cutpoints and not args.ci else None, not args.cutpoints or args.ci)
                for source in sources]
        if args.ci:
            plan += [(source, planned(targets, tiers), args.layer or ["obj"], None, True) for source, tiers in CI_PLAN]
            plan += [(source, planned(targets, tiers), ["mir"], names, False) for source, tiers, names in CUT_PLAN]
        exact_abi = 0
        for source, chosen, picked, cut, checks in plan:
            try:
                modes = LEVELS if not args.level and Path(source).resolve() == ABI_CORPUS else levels
                exact_abi += run_source(solver, build, source, modes, chosen, picked, args.steps, totals,
                                        args.verbose, cut, cuts, checks)
            except Unsupported as error:
                if Path(source).resolve().parent == CORPUS:
                    print(f"tv-direct: {error.detail}", file=sys.stderr)
                    solver.close()
                    return 2
                print(f"tv-direct: SKIP:{error.reason} {source}: {error.detail}")
                if error.reason in ("does_not_compile", "malformed_mir"):
                    hard_fail = True
        if exact_abi:
            print(f"tv-direct aggregate ABI: {exact_abi} exact proofs")
            if args.ci and args.min_proved is None:
                floor += exact_abi
        total = tv.Report()
        for (short, layer), report in totals.items():
            print(f"tv-direct [{short}/{layer}]: {tv.summary(report)}")
            total.extend(report)
        cut_proved = []
        cut_steps = set()
        for short, record in cuts.items():
            print(f"tv-direct cut-point [{short}/mir]: {len(record.proved)} proved, {len(record.failed)} failed, "
                  f"{len(record.skipped)} unsupported, VF {','.join(map(str, sorted(record.steps)))}")
            for title, reason, detail in record.skipped:
                print(f"  SKIP:{reason} {title}: {detail}")
            cut_proved += record.proved
            cut_steps |= record.steps
            if record.failed or (args.ci and record.skipped):
                hard_fail = True
            if args.cutpoints and not args.ci and not record.proved:
                print(f"tv-direct cut-point [{short}/mir]: 0 loops proved by induction")
                hard_fail = True
        if cuts:
            print(f"tv-direct cut-point: {len(cut_proved)} loops proved by induction, steps per post iteration "
                  f"{','.join(map(str, sorted(cut_steps)))}")
        if args.cutpoints and not args.ci and not cuts:
            hard_fail = True
        if args.verbose:
            for seconds, label in sorted(total.times, reverse=True)[:15]:
                print(f"  {seconds:6.2f}s {label}")
        timeout_only = False
        if sources:
            proved = len(total.proved) + len(total.bounded)
            failing = [label for label, reason, _ in total.skipped if reason == "unimplemented_opcode"]
            malformed = [label for label, reason, _ in total.skipped if reason == "malformed_mir"]
            hard_unknown = [item for item in total.unknown if not is_expected_unknown(item[1])]
            if total.refuted or hard_unknown or proved < floor:
                hard_fail = True
            if malformed:
                print(f"tv-direct: {len(malformed)} functions have malformed MIR")
                hard_fail = True
            if failing and (args.ci or any(Path(s).resolve().parent == CORPUS for s in sources)):
                print(f"tv-direct: {len(failing)} functions use instructions the lifters do not know")
                hard_fail = True
            if proved < floor:
                print(f"tv-direct: {proved} proved is below the floor of {floor}")
            timeout_only = bool(total.unknown) and not hard_fail
        if args.self_test:
            from .selftest import self_test
            if not self_test(solver, build, args.steps):
                hard_fail = True
    solver.close()
    print(f"tv-direct: {time.monotonic() - started:.1f}s")
    if hard_fail:
        return 2
    return 1 if timeout_only else 0
