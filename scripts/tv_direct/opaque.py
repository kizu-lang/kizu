import re

from .engine import Unsupported
from .floats import theory

LIBM = {"fma": ("fma", 64), "fmaf": ("fma", 32), "floor": ("floor", 64), "floorf": ("floor", 32),
        "ceil": ("ceil", 64), "ceilf": ("ceil", 32), "trunc": ("trunc", 64), "truncf": ("trunc", 32)}
WORLD = "world"
WORLD_TYPE = ("int", 64, False, None)
VOID = ("void",)
SAFE = re.compile(r"[^A-Za-z0-9_]")


def sort(width):
    return f"(_ BitVec {width})"


def width_of(ty):
    if ty[0] in ("int", "float"):
        return ty[1]
    raise Unsupported("unsupported_abi", f"an external call passes {ty}")


class Signature:
    def __init__(self, name, params, ret):
        self.name = name
        self.params = params
        self.ret = ret
        self.label = SAFE.sub("_", name)
        for ty in params:
            width_of(ty)
        if ret != VOID:
            width_of(ret)


class Opaque:
    def __init__(self, query, module, types):
        self.query = query
        self.signatures = {}
        self.broken = {}
        for function in module.functions.values():
            for block in function.blocks:
                for instr in block.instrs:
                    if not (instr.extern and instr.op.startswith("call.")):
                        continue
                    name = instr.op[5:]
                    params = [types.resolve(type_name) for _, type_name in instr.args]
                    ret = types.resolve(instr.result[1]) if instr.result else VOID
                    try:
                        self.signatures[name] = Signature(name, params, ret)
                    except Unsupported as error:
                        self.broken[name] = error

    def lookup(self, symbol):
        for name in (symbol, symbol[1:] if symbol.startswith("_") else None):
            if name is None:
                continue
            if name in self.broken:
                raise self.broken[name]
            found = self.signatures.get(name)
            if found is not None:
                return found
        return None

    def declare(self, name, arguments, result):
        key = ("opaque", name)
        floats = theory(self.query)
        floats.define(key, [f"(declare-fun {name} ({' '.join(arguments)}) {result})"])
        return name

    def call(self, signature, world, values):
        arguments = [sort(64)] + [sort(width_of(ty)) for ty in signature.params]
        applied = " ".join([world] + list(values))
        after = self.declare(f"opaque_world_{signature.label}", arguments, sort(64))
        world_out = self.query.bind(f"({after} {applied})", sort(64))
        if signature.ret == VOID:
            return None, world_out
        width = width_of(signature.ret)
        result = self.declare(f"opaque_ret_{signature.label}", arguments, sort(width))
        return self.query.bind(f"({result} {applied})", sort(width)), world_out


def libm(symbol):
    for name in (symbol, symbol[1:] if symbol.startswith("_") else None):
        if name in LIBM:
            return LIBM[name]
    return None


def pure(query, kind, width, values):
    floats = theory(query)
    if kind == "fma":
        return floats.fma(values[0], values[1], values[2], width)
    return floats.unary(kind, values[0], width)

