from dataclasses import dataclass

from . import engine as E
from .engine import Unsupported, bits, and_, or_, not_, ite, op2, extract, zext, sext, concat
from . import x86_64_simd as V
from .floats import theory, ucomis_flags
from .opaque import WORLD, libm, pure

REGS = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
        "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]
FLAGS = ("CF", "ZF", "SF", "OF", "PF")
ALU = ["add", "or", "adc", "sbb", "and", "sub", "xor", "cmp"]
SHIFTS = ["rol", "ror", "rcl", "rcr", "shl", "shr", "sal", "sar"]
FLOAT_0F = (set(range(0x51, 0x60)) - {0x54, 0x55, 0x56}) | set(range(0x2A, 0x30)) | \
    {0x14, 0x15, 0x16, 0x17, 0x12, 0x13, 0xC2, 0xC6}
SCALAR = {0x51: "sqrt", 0x58: "add", 0x59: "mul", 0x5C: "sub", 0x5E: "div", 0x5A: "cvt", 0x2A: "cvtsi"}
FMA = {0x99: "132", 0xA9: "213", 0xB9: "231"}
SYSV_INT = ["rdi", "rsi", "rdx", "rcx", "r8", "r9"]
WIN64_INT = ["rcx", "rdx", "r8", "r9"]
SYSV_VOLATILE = ["rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11"]
WIN64_VOLATILE = ["rax", "rcx", "rdx", "r8", "r9", "r10", "r11"]


class Undecodable(Unsupported):
    def __init__(self, detail):
        super().__init__("unimplemented_opcode", detail)


@dataclass
class Insn:
    addr: int
    length: int
    op: str
    ops: tuple = ()
    width: int = 8
    cc: int = None
    target: int = None
    vex: bool = False

    @property
    def next(self):
        return self.addr + self.length


def reg(number, size, high=False):
    return ("reg", number, size, high)


class Decoder:
    def __init__(self, data, addr):
        self.data = data
        self.addr = addr
        self.i = 0
        self.rex = 0
        self.opsize = False
        self.rep = None
        self.vex = None

    def byte(self):
        if self.i >= len(self.data):
            raise Undecodable(f"truncated at {self.addr:#x}")
        value = self.data[self.i]
        self.i += 1
        return value

    def imm(self, size, signed=True):
        raw = self.data[self.i:self.i + size]
        if len(raw) < size:
            raise Undecodable(f"truncated at {self.addr:#x}")
        self.i += size
        return int.from_bytes(raw, "little", signed=signed)

    def modrm(self, size):
        value = self.byte()
        mod = value >> 6
        reg_field = ((value >> 3) & 7) | (8 if self.rex & 4 else 0)
        rm = value & 7
        if mod == 3:
            number = rm | (8 if self.rex & 1 else 0)
            high = size == 1 and not self.rex and 4 <= rm <= 7 and self.vex is None
            return reg_field, reg(number - 4 if high else number, size, high)
        base = None
        index = None
        scale = 1
        if rm == 4:
            sib = self.byte()
            scale = 1 << (sib >> 6)
            index_field = ((sib >> 3) & 7) | (8 if self.rex & 2 else 0)
            if index_field != 4:
                index = index_field
            base_field = sib & 7
            if base_field == 5 and mod == 0:
                base = None
                disp = self.imm(4)
                return reg_field, ("mem", base, index, scale, disp, size)
            base = base_field | (8 if self.rex & 1 else 0)
        elif rm == 5 and mod == 0:
            disp = self.imm(4)
            return reg_field, ("mem", "rip", None, 1, disp, size)
        else:
            base = rm | (8 if self.rex & 1 else 0)
        disp = 0
        if mod == 1:
            disp = self.imm(1)
        elif mod == 2:
            disp = self.imm(4)
        return reg_field, ("mem", base, index, scale, disp, size)

    def greg(self, number, size):
        high = size == 1 and not self.rex and 4 <= number <= 7 and self.vex is None
        return reg(number - 4 if high else number, size, high)


def with_size(operand, size):
    if operand[0] == "reg":
        return reg(operand[1], size, False)
    if operand[0] == "mem":
        return operand[:5] + (size,)
    return operand


def decode(data, addr):
    d = Decoder(data, addr)
    while True:
        c = d.byte()
        if c == 0x66:
            d.opsize = True
        elif c in (0xF2, 0xF3):
            d.rep = c
        elif c in (0x2E, 0x3E, 0x26, 0x36):
            continue
        elif c in (0x64, 0x65, 0x67, 0xF0):
            raise Undecodable(f"prefix {c:#x} at {addr:#x}")
        else:
            break
    if 0x40 <= c <= 0x4F:
        d.rex = c
        c = d.byte()
    if c in (0xC4, 0xC5):
        insn = decode_vex(d, c)
        insn.vex = True
    elif c == 0x62:
        insn = decode_evex(d)
        insn.vex = True
    else:
        insn = decode_main(d, c, 8 if d.rex & 8 else (2 if d.opsize else 4))
    insn.length = d.i
    return insn


def make(d, op, ops=(), width=8, cc=None, target=None):
    return Insn(d.addr, 0, op, tuple(ops), width, cc, target)


def decode_main(d, c, size):
    if c < 0x40 and c & 7 < 6:
        op = ALU[c >> 3]
        form = c & 7
        if form == 0:
            r, m = d.modrm(1)
            return make(d, op, (m, d.greg(r, 1)), 1)
        if form == 1:
            r, m = d.modrm(size)
            return make(d, op, (m, reg(r, size)), size)
        if form == 2:
            r, m = d.modrm(1)
            return make(d, op, (d.greg(r, 1), m), 1)
        if form == 3:
            r, m = d.modrm(size)
            return make(d, op, (reg(r, size), m), size)
        if form == 4:
            return make(d, op, (reg(0, 1), ("imm", d.imm(1))), 1)
        return make(d, op, (reg(0, size), ("imm", d.imm(min(size, 4)))), size)
    if 0x50 <= c <= 0x57:
        return make(d, "push", (reg((c & 7) | (8 if d.rex & 1 else 0), 8),), 8)
    if 0x58 <= c <= 0x5F:
        return make(d, "pop", (reg((c & 7) | (8 if d.rex & 1 else 0), 8),), 8)
    if c == 0x63:
        r, m = d.modrm(4)
        if size == 8:
            return make(d, "movsx", (reg(r, 8), m), 8)
        return make(d, "mov", (reg(r, size), with_size(m, size)), size)
    if c == 0x68:
        return make(d, "push", (("imm", d.imm(4)),), 8)
    if c == 0x6A:
        return make(d, "push", (("imm", d.imm(1)),), 8)
    if c in (0x69, 0x6B):
        r, m = d.modrm(size)
        value = d.imm(min(size, 4) if c == 0x69 else 1)
        return make(d, "imul3", (reg(r, size), m, ("imm", value)), size)
    if 0x70 <= c <= 0x7F:
        rel = d.imm(1)
        return make(d, "jcc", (), 8, c & 15, d.addr + d.i + rel)
    if c in (0x80, 0x81, 0x83):
        width = 1 if c == 0x80 else size
        r, m = d.modrm(width)
        value = d.imm(1 if c != 0x81 else min(size, 4))
        return make(d, ALU[r & 7], (m, ("imm", value)), width)
    if c in (0x84, 0x85):
        width = 1 if c == 0x84 else size
        r, m = d.modrm(width)
        return make(d, "test", (m, d.greg(r, width)), width)
    if c in (0x86, 0x87):
        width = 1 if c == 0x86 else size
        r, m = d.modrm(width)
        if m[0] == "mem":
            raise Unsupported("concurrency_atomic", "xchg with memory")
        return make(d, "xchg", (m, d.greg(r, width)), width)
    if c in (0x88, 0x89, 0x8A, 0x8B):
        width = 1 if c in (0x88, 0x8A) else size
        r, m = d.modrm(width)
        if c in (0x88, 0x89):
            return make(d, "mov", (m, d.greg(r, width)), width)
        return make(d, "mov", (d.greg(r, width), m), width)
    if c == 0x8D:
        r, m = d.modrm(size)
        return make(d, "lea", (reg(r, size), m), size)
    if c == 0x8F:
        r, m = d.modrm(8)
        return make(d, "pop", (m,), 8)
    if c == 0x90:
        if d.rex & 1:
            return make(d, "xchg", (reg(8, size), reg(0, size)), size)
        return make(d, "nop")
    if 0x91 <= c <= 0x97:
        return make(d, "xchg", (reg((c & 7) | (8 if d.rex & 1 else 0), size), reg(0, size)), size)
    if c == 0x98:
        return make(d, "cbw", (), size)
    if c == 0x99:
        return make(d, "cwd", (), size)
    if c == 0x9C:
        return make(d, "pushf")
    if c == 0x9D:
        return make(d, "popf")
    if c in (0xA8, 0xA9):
        width = 1 if c == 0xA8 else size
        return make(d, "test", (reg(0, width), ("imm", d.imm(min(width, 4)))), width)
    if 0xB0 <= c <= 0xB7:
        return make(d, "mov", (d.greg((c & 7) | (8 if d.rex & 1 else 0), 1), ("imm", d.imm(1))), 1)
    if 0xB8 <= c <= 0xBF:
        number = (c & 7) | (8 if d.rex & 1 else 0)
        if size == 8:
            return make(d, "mov", (reg(number, 8), ("imm", d.imm(8))), 8)
        return make(d, "mov", (reg(number, size), ("imm", d.imm(size))), size)
    if c in (0xC0, 0xC1, 0xD0, 0xD1, 0xD2, 0xD3):
        width = 1 if c in (0xC0, 0xD0, 0xD2) else size
        r, m = d.modrm(width)
        if c in (0xC0, 0xC1):
            amount = ("imm", d.imm(1, False))
        elif c in (0xD0, 0xD1):
            amount = ("imm", 1)
        else:
            amount = reg(1, 1)
        op = SHIFTS[r & 7]
        if op in ("rcl", "rcr"):
            raise Undecodable(f"{op} at {d.addr:#x}")
        return make(d, "shl" if op == "sal" else op, (m, amount), width)
    if c == 0xC3:
        return make(d, "ret")
    if c in (0xC6, 0xC7):
        width = 1 if c == 0xC6 else size
        r, m = d.modrm(width)
        return make(d, "mov", (m, ("imm", d.imm(min(width, 4)))), width)
    if c == 0xCC:
        return make(d, "ud2")
    if c == 0xE8:
        rel = d.imm(4)
        return make(d, "call", (), 8, None, d.addr + d.i + rel)
    if c == 0xE9:
        rel = d.imm(4)
        return make(d, "jmp", (), 8, None, d.addr + d.i + rel)
    if c == 0xEB:
        rel = d.imm(1)
        return make(d, "jmp", (), 8, None, d.addr + d.i + rel)
    if c == 0xF4:
        return make(d, "ud2")
    if c in (0xF6, 0xF7):
        width = 1 if c == 0xF6 else size
        r, m = d.modrm(width)
        kind = r & 7
        if kind in (0, 1):
            return make(d, "test", (m, ("imm", d.imm(min(width, 4)))), width)
        return make(d, ["", "", "not", "neg", "mul", "imul1", "div", "idiv"][kind], (m,), width)
    if c in (0xFE, 0xFF):
        width = 1 if c == 0xFE else size
        r, m = d.modrm(width)
        kind = r & 7
        if kind == 0:
            return make(d, "inc", (m,), width)
        if kind == 1:
            return make(d, "dec", (m,), width)
        if c == 0xFF and kind == 2:
            return make(d, "callr", (with_size(m, 8),), 8)
        if c == 0xFF and kind == 4:
            return make(d, "jmpr", (with_size(m, 8),), 8)
        if c == 0xFF and kind == 6:
            return make(d, "push", (with_size(m, 8),), 8)
        raise Undecodable(f"{c:#x} /{kind} at {d.addr:#x}")
    if c == 0x0F:
        return decode_0f(d, size)
    raise Undecodable(f"{c:#04x} at {d.addr:#x}")


def xmm_operand(d, operand, size):
    if operand[0] == "reg":
        return ("xmm", operand[1])
    return operand[:5] + (size,)


def decode_0f(d, size):
    c = d.byte()
    if c == 0x0B:
        return make(d, "ud2")
    if c == 0x05:
        raise Unsupported("sys_intrinsic", "syscall")
    if c == 0x1E and d.rep == 0xF3:
        d.byte()
        return make(d, "nop")
    if c == 0x1F or 0x18 <= c <= 0x1E:
        d.modrm(size)
        return make(d, "nop")
    if 0x40 <= c <= 0x4F:
        r, m = d.modrm(size)
        return make(d, "cmov", (reg(r, size), m), size, c & 15)
    if 0x80 <= c <= 0x8F:
        rel = d.imm(4)
        return make(d, "jcc", (), 8, c & 15, d.addr + d.i + rel)
    if 0x90 <= c <= 0x9F:
        r, m = d.modrm(1)
        return make(d, "setcc", (m,), 1, c & 15)
    if c in (0xA3, 0xAB, 0xB3, 0xBB):
        r, m = d.modrm(size)
        op = {0xA3: "bt", 0xAB: "bts", 0xB3: "btr", 0xBB: "btc"}[c]
        return make(d, op, (m, reg(r, size)), size)
    if c == 0xBA:
        r, m = d.modrm(size)
        kind = r & 7
        if kind < 4:
            raise Undecodable(f"0f ba /{kind}")
        return make(d, ["bt", "bts", "btr", "btc"][kind - 4], (m, ("imm", d.imm(1, False))), size)
    if c in (0xA4, 0xA5, 0xAC, 0xAD):
        r, m = d.modrm(size)
        amount = ("imm", d.imm(1, False)) if c in (0xA4, 0xAC) else reg(1, 1)
        return make(d, "shld" if c < 0xA8 else "shrd", (m, reg(r, size), amount), size)
    if c == 0xAF:
        r, m = d.modrm(size)
        return make(d, "imul2", (reg(r, size), m), size)
    if c in (0xB6, 0xB7, 0xBE, 0xBF):
        src = 1 if c in (0xB6, 0xBE) else 2
        r, m = d.modrm(src)
        return make(d, "movzx" if c < 0xBE else "movsx", (reg(r, size), m), size)
    if c in (0xBC, 0xBD, 0xB8):
        r, m = d.modrm(size)
        if c == 0xB8:
            if d.rep != 0xF3:
                raise Undecodable("jmpe")
            return make(d, "popcnt", (reg(r, size), m), size)
        if d.rep == 0xF3:
            return make(d, "tzcnt" if c == 0xBC else "lzcnt", (reg(r, size), m), size)
        return make(d, "bsf" if c == 0xBC else "bsr", (reg(r, size), m), size)
    if 0xC8 <= c <= 0xCF:
        return make(d, "bswap", (reg((c & 7) | (8 if d.rex & 1 else 0), size),), size)
    if c in (0xB0, 0xB1, 0xC0, 0xC1, 0xC7, 0xAE):
        raise Unsupported("concurrency_atomic", f"0f {c:02x}")
    if c in (0xA2, 0x31, 0x01):
        raise Unsupported("sys_intrinsic", f"0f {c:02x}")
    return decode_sse(d, c, size)


def decode_sse(d, c, size):
    prefix = d.rep if d.rep else (0x66 if d.opsize else None)
    if prefix == 0x66:
        size = 8 if d.rex & 8 else 4
    if c in (0x10, 0x11, 0x28, 0x29) or (c in (0x6F, 0x7F) and prefix in (0x66, 0xF3)):
        r, m = d.modrm(16)
        width = 16
        if c in (0x10, 0x11) and prefix == 0xF2:
            width = 8
        elif c in (0x10, 0x11) and prefix == 0xF3:
            width = 4
        load = c in (0x10, 0x28, 0x6F)
        rm = xmm_operand(d, m, width)
        aligned = 1 if c in (0x28, 0x29) or (c in (0x6F, 0x7F) and prefix == 0x66) else 0
        if load:
            return make(d, "xmov", (("xmm", r), rm), width, aligned)
        return make(d, "xmov", (rm, ("xmm", r)), width, aligned)
    if c == 0x6E and prefix == 0x66:
        r, m = d.modrm(size)
        return make(d, "movd_in", (("xmm", r), m), size)
    if c == 0x7E and prefix == 0x66:
        r, m = d.modrm(size)
        return make(d, "movd_out", (m, ("xmm", r)), size)
    if c == 0x7E and prefix == 0xF3:
        r, m = d.modrm(8)
        return make(d, "movq_low", (("xmm", r), xmm_operand(d, m, 8)), 8)
    if c == 0xD6 and prefix == 0x66:
        r, m = d.modrm(8)
        return make(d, "movq_store", (xmm_operand(d, m, 8), ("xmm", r)), 8)
    if c in (0xEF, 0x57) and prefix in (0x66, None):
        r, m = d.modrm(16)
        return make(d, "xxor", (("xmm", r), xmm_operand(d, m, 16)), 16)
    vmap, op = 1, c
    scalar = scalar_float(d, c, prefix, None)
    if scalar is not None:
        return scalar
    if c in (0x38, 0x3A):
        vmap, op = (2 if c == 0x38 else 3), d.byte()
    elif c in FLOAT_0F:
        d.modrm(size)
        raise Unsupported("float_arith", f"0f {c:02x}")
    pp = {None: 0, 0x66: 1, 0xF3: 2, 0xF2: 3}[prefix]
    return V.decode(d, V.Fields("sse", vmap, pp, 128, None, bool(d.rex & 8)), op, make)


def scalar_float(d, c, prefix, vvvv):
    if c in (0x2E, 0x2F) and prefix in (None, 0x66):
        width = 8 if prefix == 0x66 else 4
        r, m = d.modrm(16)
        return make(d, "ucomis", (("xmm", r), xmm_operand(d, m, width)), width)
    if c not in SCALAR or prefix not in (0xF2, 0xF3):
        return None
    width = 8 if prefix == 0xF2 else 4
    if c == 0x2A:
        r, m = d.modrm(8 if d.rex & 8 else 4)
        source = m if m[0] == "mem" else reg(m[1], m[2])
    else:
        r, m = d.modrm(16)
        source = xmm_operand(d, m, width)
    first = ("xmm", vvvv) if vvvv is not None else ("xmm", r)
    return make(d, "fscalar", (SCALAR[c], ("xmm", r), first, source), width)


def decode_vex(d, c):
    first = d.byte()
    if c == 0xC5:
        r = not (first >> 7)
        x = b = False
        mmmmm = 1
        w = False
        second = first
    else:
        r = not (first >> 7)
        x = not ((first >> 6) & 1)
        b = not ((first >> 5) & 1)
        mmmmm = first & 31
        second = d.byte()
        w = bool(second >> 7)
    vvvv = (~second >> 3) & 15
    length = (second >> 2) & 1
    pp = second & 3
    d.rex = (8 if w else 0) | (4 if r else 0) | (2 if x else 0) | (1 if b else 0)
    d.vex = (mmmmm, pp, length, vvvv)
    op = d.byte()
    size = 8 if w else 4
    if mmmmm == 1 and op == 0x77:
        return make(d, "vzeroall" if length else "vzeroupper")
    if mmmmm == 2 and op in (0xF2, 0xF3, 0xF5, 0xF6, 0xF7) and length == 0:
        reg_field, m = d.modrm(size)
        if op == 0xF2:
            return finish(d, make(d, "andn", (reg(reg_field, size), reg(vvvv, size), m), size))
        if op == 0xF3:
            kind = reg_field & 7
            name = {1: "blsr", 2: "blsmsk", 3: "blsi"}.get(kind)
            if name is None:
                raise Undecodable(f"vex f3 /{kind}")
            return finish(d, make(d, name, (reg(vvvv, size), m), size))
        if op == 0xF5 and pp == 0:
            return finish(d, make(d, "bzhi", (reg(reg_field, size), m, reg(vvvv, size)), size))
        if op == 0xF6 and pp == 3:
            return finish(d, make(d, "mulx", (reg(reg_field, size), reg(vvvv, size), m), size))
        if op == 0xF7:
            name = {1: "shlx", 2: "sarx", 3: "shrx", 0: "bextr"}[pp]
            if name == "bextr":
                raise Undecodable("bextr")
            return finish(d, make(d, name, (reg(reg_field, size), m, reg(vvvv, size)), size))
        raise Undecodable(f"vex 0f38 {op:02x}")
    if mmmmm == 3 and op == 0xF0 and pp == 3:
        reg_field, m = d.modrm(size)
        return finish(d, make(d, "rorx", (reg(reg_field, size), m, ("imm", d.imm(1, False))), size))
    if mmmmm == 2 and pp == 1 and op in FMA:
        reg_field, m = d.modrm(16)
        width = 8 if w else 4
        return finish(d, make(d, "fma", (FMA[op], ("xmm", reg_field), ("xmm", vvvv), xmm_operand(d, m, width)),
                              width))
    if mmmmm == 1:
        prefix = {0: None, 1: 0x66, 2: 0xF3, 3: 0xF2}[pp]
        scalar = scalar_float(d, op, prefix, vvvv)
        if scalar is not None:
            return finish(d, scalar)
    if length == 0 and mmmmm == 1:
        prefix = {0: None, 1: 0x66, 2: 0xF3, 3: 0xF2}[pp]
        if op in (0x10, 0x11, 0x28, 0x29) or (op in (0x6F, 0x7F) and prefix in (0x66, 0xF3)):
            reg_field, m = d.modrm(16)
            width = 16
            if op in (0x10, 0x11) and prefix == 0xF2:
                width = 8
            elif op in (0x10, 0x11) and prefix == 0xF3:
                width = 4
            rm = xmm_operand(d, m, width)
            load = op in (0x10, 0x28, 0x6F)
            if width < 16 and rm[0] == "xmm":
                dst, low = (("xmm", reg_field), rm) if load else (rm, ("xmm", reg_field))
                return finish(d, make(d, "fscalar", ("merge", dst, ("xmm", vvvv), low), width))
            if load:
                return finish(d, make(d, "xmov_vex", (("xmm", reg_field), rm), width))
            return finish(d, make(d, "xmov_vex", (rm, ("xmm", reg_field)), width))
        if op == 0x6E and prefix == 0x66:
            reg_field, m = d.modrm(size)
            return finish(d, make(d, "movd_in", (("xmm", reg_field), m), size))
        if op == 0x7E and prefix == 0x66:
            reg_field, m = d.modrm(size)
            return finish(d, make(d, "movd_out", (m, ("xmm", reg_field)), size))
        if op == 0x7E and prefix == 0xF3:
            reg_field, m = d.modrm(8)
            return finish(d, make(d, "movq_low", (("xmm", reg_field), xmm_operand(d, m, 8)), 8))
        if op == 0xD6 and prefix == 0x66:
            reg_field, m = d.modrm(8)
            return finish(d, make(d, "movq_store", (xmm_operand(d, m, 8), ("xmm", reg_field)), 8))
        if op in (0xEF, 0x57) and prefix in (0x66, None):
            reg_field, m = d.modrm(16)
            return finish(d, make(d, "vxor", (("xmm", reg_field), ("xmm", vvvv), xmm_operand(d, m, 16)), 16))
    return V.decode(d, V.Fields("vex", mmmmm, pp, 128 << length, vvvv, w), op, make)


def decode_evex(d):
    p0 = d.byte()
    p1 = d.byte()
    p2 = d.byte()
    if p1 & 4 == 0:
        raise Undecodable(f"evex at {d.addr:#x}")
    r = not (p0 >> 7) & 1
    x = not (p0 >> 6) & 1
    b = not (p0 >> 5) & 1
    r_high = not (p0 >> 4) & 1
    w = bool(p1 >> 7)
    vvvv = ((~p1 >> 3) & 15) | (0 if (p2 >> 3) & 1 else 16)
    pp = p1 & 3
    length = (p2 >> 5) & 3
    if p2 & 0x97:
        raise Unsupported("simd", "evex masking or embedded broadcast")
    if length == 3:
        raise Undecodable(f"evex length at {d.addr:#x}")
    d.rex = (8 if w else 0) | (4 if r else 0) | (2 if x else 0) | (1 if b else 0)
    d.vex = (p0 & 7, pp, length, vvvv)
    op = d.byte()
    fields = V.Fields("evex", p0 & 7, pp, 128 << length, vvvv, w, 16 if r_high else 0, 16 if x else 0)
    return V.decode(d, fields, op, make)


def finish(d, insn):
    return insn


TERMINATORS = ("jcc", "jmp", "ret", "ud2", "call", "jmpr", "callr", "tail")


@dataclass
class Block:
    start: int
    insns: list
    succs: list
    kind: str
    table: list = None


class X86Lifter:
    arch = "x86_64"
    sret_register = "rax"

    def gp_argument(self, index):
        places = WIN64_INT if self.windows else SYSV_INT + ["r10", "r11", "rax"]
        if index >= len(places):
            raise Unsupported("unsupported_abi", "too many GP arguments")
        return places[index]

    def stack_arguments(self, top):
        return top + (32 if self.windows else 0)

    def return_registers(self, c_return):
        if c_return:
            return ("rax", "rdx")
        return WIN64_INT if self.windows else SYSV_INT[:4]
    opaque = None

    def __init__(self, obj, windows, vector_bits=128):
        self.obj = obj
        self.windows = windows
        self.vector_bits = vector_bits
        self.simd = V.X86Simd(self)
        self.programs = {}
        self.islands = {}

    def sort(self, name):
        return f"(_ BitVec {self.vector_bits})" if name.startswith("xmm") else "(_ BitVec 64)"

    def fetch(self, addr):
        data = self.obj.code_bytes(addr, 15)
        if data is None:
            for size in range(14, 0, -1):
                data = self.obj.code_bytes(addr, size)
                if data is not None:
                    break
        if data is None:
            raise Undecodable(f"no code at {addr:#x}")
        return decode(data, addr)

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
        work = [(start, None)]
        seen = set()
        while work:
            addr, last_cmp = work.pop()
            while True:
                if addr in seen:
                    break
                if not start <= addr < end:
                    raise Undecodable(f"control leaves {function.name} at {addr:#x}")
                seen.add(addr)
                insn = self.fetch(addr)
                insns[addr] = insn
                if insn.op == "cmp" and insn.ops[1][0] == "imm":
                    last_cmp = insn.ops[1][1]
                if insn.op == "jmp" and not start <= insn.target < end:
                    insn.op = "tail"
                    break
                if insn.op in ("jcc", "jmp"):
                    leaders.add(insn.target)
                    work.append((insn.target, last_cmp))
                    if insn.op == "jmp":
                        break
                    leaders.add(insn.next)
                elif insn.op in ("call", "callr"):
                    leaders.add(insn.next)
                elif insn.op == "jmpr":
                    targets = self.jump_table(insns, addr, last_cmp, function)
                    tables[addr] = targets
                    for target in targets:
                        leaders.add(target)
                        work.append((target, None))
                    break
                elif insn.op in ("ret", "ud2"):
                    break
                addr = insn.next
        blocks = {}
        succs = {}
        ordered = sorted(insns)
        for leader in sorted(leaders):
            if leader not in insns:
                raise Undecodable(f"branch into the middle of an instruction at {leader:#x}")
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
            if last.op == "jcc":
                nexts = [last.target, last.next]
            elif last.op == "jmp":
                nexts = [last.target]
            elif last.op in ("call", "callr"):
                nexts = [last.next]
            elif last.op == "jmpr":
                nexts = list(tables[last.addr])
            elif last.op in ("ret", "ud2", "tail"):
                nexts = []
            else:
                nexts = [last.next]
            blocks[leader] = Block(leader, body, nexts, last.op, tables.get(last.addr))
            succs[leader] = [n for n in nexts if n in insns]
        del ordered
        return E.Lifted(function.name, start, blocks, succs)

    def jump_table(self, insns, addr, last_cmp, function):
        anchor = None
        for at in sorted(insns, reverse=True):
            if at >= addr:
                continue
            insn = insns[at]
            if insn.op == "lea" and insn.ops[1][1] == "rip":
                anchor = insn.next + insn.ops[1][4]
                break
            if addr - at > 32:
                break
        if anchor is None or last_cmp is None:
            raise Unsupported("indirect_unknown", f"indirect jump at {addr:#x}")
        count = last_cmp + 1
        raw = self.obj.read(anchor, 4 * count)
        if raw is None:
            raise Unsupported("indirect_unknown", f"jump table at {anchor:#x}")
        targets = []
        for index in range(count):
            offset = int.from_bytes(raw[4 * index:4 * index + 4], "little", signed=True)
            targets.append(anchor + offset)
            self.islands[anchor + 4 * index] = raw[4 * index:4 * index + 4]
        return targets

    def gp(self, state, operand):
        _, number, size, high = operand
        full = state.regs[REGS[number]]
        if size == 8:
            return full
        if high:
            return extract(15, 8, full)
        return extract(8 * size - 1, 0, full)

    def set_gp(self, machine, state, operand, value):
        _, number, size, high = operand
        name = REGS[number]
        full = state.regs[name]
        if size == 8:
            result = value
        elif size == 4:
            result = zext(value, 32, 64)
        elif high:
            result = concat(extract(63, 16, full), value, extract(7, 0, full))
        else:
            result = concat(extract(63, 8 * size, full), value)
        state.regs[name] = machine.ctx.bind(result) if result.startswith("(") and len(result) > 40 else result

    def address(self, machine, state, insn, operand):
        _, base, index, scale, disp, _ = operand
        ctx = machine.ctx
        if base == "rip":
            return bits(insn.next + disp, 64)
        total = bits(disp, 64)
        if index is not None:
            scaled = op2("bvmul", state.regs[REGS[index]], bits(scale, 64), 64)
            total = ctx.add(scaled, total)
        if base is not None:
            total = ctx.add(state.regs[REGS[base]], total)
        return total

    def read(self, machine, state, path, insn, operand, size=None):
        kind = operand[0]
        if kind == "reg":
            return self.gp(state, operand)
        if kind == "imm":
            width = size or insn.width
            return bits(operand[1], 8 * width)
        if kind == "mem":
            width = operand[5] if size is None else size
            at = self.address(machine, state, insn, operand)
            return self.load(machine, state, path, at, width)
        raise Undecodable(f"operand {operand}")

    def load(self, machine, state, path, at, width):
        self.check_stack(machine, state, path, at, width, False)
        value, fault = machine.mem.load(state, at, width)
        machine.trap(path, fault)
        return value

    def store(self, machine, state, path, at, value, width):
        self.check_stack(machine, state, path, at, width, True)
        fault = machine.mem.store(state, at, value, width)
        machine.trap(path, fault)

    def write(self, machine, state, path, insn, operand, value):
        if operand[0] == "reg":
            self.set_gp(machine, state, operand, value)
            return
        at = self.address(machine, state, insn, operand)
        self.store(machine, state, path, at, value, operand[5])

    def check_stack(self, machine, state, path, at, width, writing):
        value = E.num(at)
        if value is None or E.tag_of(value) != E.TAG_STACK:
            return
        sp = E.num(state.regs["rsp"])
        frame = self.frame
        low_ok = True
        if sp is not None:
            low_ok = value >= sp - (0 if self.windows else 128)
        high_ok = value + width <= frame.top
        ret_ok = not writing or value + width <= frame.sp0 or value >= frame.sp0 + 8
        if not (low_ok and high_ok and ret_ok):
            machine.violate(path, "true")

    def flags_logic(self, machine, state, result, width):
        bits_w = 8 * width
        state.flags["CF"] = "false"
        state.flags["OF"] = "false"
        self.flags_result(machine, state, result, bits_w)

    def flags_result(self, machine, state, result, bits_w):
        ctx = machine.ctx
        result = ctx.bind(result, f"(_ BitVec {bits_w})")
        state.flags["ZF"] = ctx.bind(E.is_zero(result, bits_w), "Bool")
        state.flags["SF"] = ctx.bind(E.msb(result, bits_w), "Bool")
        state.flags["PF"] = ctx.bind(E.parity(extract(7, 0, result)), "Bool")
        return result

    def havoc(self, machine, state, *names):
        for name in names:
            state.flags[name] = machine.ctx.fresh("Bool", "u")

    def cond(self, state, cc):
        f = state.flags
        base = cc >> 1
        kind = {1: "ult", 2: "eq", 3: "ule", 6: "slt", 7: "sle"}.get(base)
        if kind is not None:
            direct = E.compared((f["CF"], f["ZF"], f["SF"], f["OF"]), kind)
            if direct is not None:
                return not_(direct) if cc & 1 else direct
        if base == 0:
            term = f["OF"]
        elif base == 1:
            term = f["CF"]
        elif base == 2:
            term = f["ZF"]
        elif base == 3:
            term = or_(f["CF"], f["ZF"])
        elif base == 4:
            term = f["SF"]
        elif base == 5:
            term = f["PF"]
        elif base == 6:
            term = not_(E.eq_(f["SF"], f["OF"]))
        else:
            term = or_(f["ZF"], not_(E.eq_(f["SF"], f["OF"])))
        return not_(term) if cc & 1 else term

    def execute(self, machine, program, key, state, path):
        block = program.blocks[key]
        for insn in block.insns:
            machine.ctx.tick()
            if path.alive == "false":
                return []
            result = self.step(machine, program, state, path, insn)
            if result is not None:
                return result
        return [("goto", path.alive, block.succs[0], state)] if block.succs else []

    def step(self, machine, program, state, path, insn):
        ctx = machine.ctx
        op = insn.op
        w = insn.width
        bw = 8 * w
        if op == "nop":
            return None
        if op == "mov":
            self.write(machine, state, path, insn, insn.ops[0], self.read(machine, state, path, insn, insn.ops[1]))
            return None
        if op in ("movzx", "movsx"):
            src = insn.ops[1]
            src_w = src[2] if src[0] == "reg" else src[5]
            value = self.read(machine, state, path, insn, src)
            ext = zext if op == "movzx" else sext
            self.write(machine, state, path, insn, insn.ops[0], ext(value, 8 * src_w, bw))
            return None
        if op == "lea":
            at = self.address(machine, state, insn, insn.ops[1])
            self.set_gp(machine, state, insn.ops[0], extract(bw - 1, 0, at, 64))
            return None
        if op in ALU:
            return self.alu(machine, state, path, insn)
        if op == "test":
            a = self.read(machine, state, path, insn, insn.ops[0])
            b = self.read(machine, state, path, insn, insn.ops[1])
            if insn.ops[1][0] == "imm":
                b = bits(insn.ops[1][1], bw)
            self.flags_logic(machine, state, op2("bvand", a, b, bw), w)
            return None
        if op in ("inc", "dec"):
            a = self.read(machine, state, path, insn, insn.ops[0])
            one = bits(1, bw)
            if op == "inc":
                result = ctx.bind(op2("bvadd", a, one, bw), f"(_ BitVec {bw})")
                state.flags["OF"] = ctx.bind(op2("=", a, bits((1 << (bw - 1)) - 1, bw), bw), "Bool")
            else:
                result = ctx.bind(op2("bvsub", a, one, bw), f"(_ BitVec {bw})")
                state.flags["OF"] = ctx.bind(op2("=", a, bits(1 << (bw - 1), bw), bw), "Bool")
            self.flags_result(machine, state, result, bw)
            self.write(machine, state, path, insn, insn.ops[0], result)
            return None
        if op == "neg":
            a = self.read(machine, state, path, insn, insn.ops[0])
            result = ctx.bind(E.neg(a, bw), f"(_ BitVec {bw})")
            state.flags["CF"] = ctx.bind(not_(E.is_zero(a, bw)), "Bool")
            state.flags["OF"] = ctx.bind(op2("=", a, bits(1 << (bw - 1), bw), bw), "Bool")
            self.flags_result(machine, state, result, bw)
            self.write(machine, state, path, insn, insn.ops[0], result)
            return None
        if op == "not":
            a = self.read(machine, state, path, insn, insn.ops[0])
            self.write(machine, state, path, insn, insn.ops[0], E.bnot(a, bw))
            return None
        if op in ("shl", "shr", "sar", "rol", "ror"):
            return self.shift(machine, state, path, insn)
        if op in ("shlx", "shrx", "sarx"):
            value = self.read(machine, state, path, insn, insn.ops[1])
            amount = op2("bvand", self.gp(state, insn.ops[2]), bits(bw - 1, bw), bw)
            name = {"shlx": "bvshl", "shrx": "bvlshr", "sarx": "bvashr"}[op]
            self.set_gp(machine, state, insn.ops[0], op2(name, value, amount, bw))
            return None
        if op == "rorx":
            value = self.read(machine, state, path, insn, insn.ops[1])
            amount = insn.ops[2][1] & (bw - 1)
            self.set_gp(machine, state, insn.ops[0], E.rotate_right(value, bits(amount, bw), bw))
            return None
        if op == "xchg":
            a = self.read(machine, state, path, insn, insn.ops[0])
            b = self.read(machine, state, path, insn, insn.ops[1])
            self.write(machine, state, path, insn, insn.ops[0], b)
            self.write(machine, state, path, insn, insn.ops[1], a)
            return None
        if op == "cmov":
            value = self.read(machine, state, path, insn, insn.ops[1])
            current = self.gp(state, insn.ops[0])
            self.set_gp(machine, state, insn.ops[0], ctx.bind(ite(self.cond(state, insn.cc), value, current),
                                                                 f"(_ BitVec {bw})"))
            return None
        if op == "setcc":
            self.write(machine, state, path, insn, insn.ops[0], E.bool_bv(self.cond(state, insn.cc), 8))
            return None
        if op == "cbw":
            rax = state.regs["rax"]
            if w == 8:
                state.regs["rax"] = sext(extract(31, 0, rax), 32, 64)
            elif w == 4:
                state.regs["rax"] = zext(sext(extract(15, 0, rax), 16, 32), 32, 64)
            else:
                state.regs["rax"] = concat(extract(63, 16, rax), sext(extract(7, 0, rax), 8, 16))
            state.regs["rax"] = ctx.bind(state.regs["rax"])
            return None
        if op == "cwd":
            rax = state.regs["rax"]
            low = extract(bw - 1, 0, rax, 64)
            high = ctx.bind(ite(E.msb(low, bw), bits(-1, bw), bits(0, bw)), f"(_ BitVec {bw})")
            self.set_gp(machine, state, reg(2, w), high)
            state.extra["sign_of"] = (high, low)
            return None
        if op in ("mul", "imul1"):
            return self.wide_multiply(machine, state, path, insn)
        if op in ("imul2", "imul3"):
            a = self.read(machine, state, path, insn, insn.ops[1])
            b = self.gp(state, insn.ops[0]) if op == "imul2" else bits(insn.ops[2][1], bw)
            full = op2("bvmul", sext(a, bw, 2 * bw), sext(b, bw, 2 * bw), 2 * bw)
            full = ctx.bind(full, f"(_ BitVec {2 * bw})")
            low = ctx.bind(extract(bw - 1, 0, full), f"(_ BitVec {bw})")
            overflow = ctx.bind(not_(op2("=", full, sext(low, bw, 2 * bw), 2 * bw)), "Bool")
            state.flags["CF"] = overflow
            state.flags["OF"] = overflow
            self.havoc(machine, state, "ZF", "SF", "PF")
            self.set_gp(machine, state, insn.ops[0], low)
            return None
        if op in ("div", "idiv"):
            return self.divide(machine, state, path, insn)
        if op in ("bt", "bts", "btr", "btc"):
            base = insn.ops[0]
            if base[0] == "mem" and insn.ops[1][0] != "imm":
                raise Unsupported("unsupported_memory", "bt with a register offset into memory")
            value = self.read(machine, state, path, insn, base)
            if insn.ops[1][0] == "imm":
                index = bits(insn.ops[1][1] & (bw - 1), bw)
            else:
                index = op2("bvand", self.gp(state, insn.ops[1]), bits(bw - 1, bw), bw)
            selected = op2("bvshl", bits(1, bw), index, bw)
            state.flags["CF"] = ctx.bind(not_(E.is_zero(op2("bvand", value, selected, bw), bw)), "Bool")
            self.havoc(machine, state, "OF", "SF", "PF")
            if op != "bt":
                if op == "bts":
                    value = op2("bvor", value, selected, bw)
                elif op == "btr":
                    value = op2("bvand", value, E.bnot(selected, bw), bw)
                else:
                    value = op2("bvxor", value, selected, bw)
                self.write(machine, state, path, insn, base, value)
            return None
        if op in ("bsf", "bsr", "tzcnt", "lzcnt", "popcnt"):
            src = self.read(machine, state, path, insn, insn.ops[1])
            zero = ctx.bind(E.is_zero(src, bw), "Bool")
            if op == "popcnt":
                result = E.popcount(src, bw)
                self.set_gp(machine, state, insn.ops[0], ctx.bind(result, f"(_ BitVec {bw})"))
                state.flags.update({"ZF": zero, "CF": "false", "OF": "false", "SF": "false", "PF": "false"})
                return None
            if op in ("tzcnt", "lzcnt"):
                result = ctx.bind(E.count_trailing(src, bw) if op == "tzcnt" else E.count_leading(src, bw),
                                  f"(_ BitVec {bw})")
                self.set_gp(machine, state, insn.ops[0], result)
                state.flags["CF"] = zero
                state.flags["ZF"] = ctx.bind(E.is_zero(result, bw), "Bool")
                self.havoc(machine, state, "OF", "SF", "PF")
                return None
            index = E.count_trailing(src, bw) if op == "bsf" else \
                op2("bvsub", bits(bw - 1, bw), E.count_leading(src, bw), bw)
            current = self.gp(state, insn.ops[0])
            result = ctx.bind(ite(zero, current, index), f"(_ BitVec {bw})")
            self.set_gp(machine, state, insn.ops[0], result)
            state.flags["ZF"] = zero
            self.havoc(machine, state, "CF", "OF", "SF", "PF")
            return None
        if op == "bswap":
            value = self.gp(state, insn.ops[0])
            self.set_gp(machine, state, insn.ops[0], E.reverse_bytes(value, bw))
            return None
        if op == "andn":
            a = self.gp(state, insn.ops[1])
            b = self.read(machine, state, path, insn, insn.ops[2])
            result = op2("bvand", E.bnot(a, bw), b, bw)
            result = self.flags_result(machine, state, result, bw)
            state.flags["CF"] = "false"
            state.flags["OF"] = "false"
            self.havoc(machine, state, "PF")
            self.set_gp(machine, state, insn.ops[0], result)
            return None
        if op in ("blsi", "blsr", "blsmsk"):
            src = self.read(machine, state, path, insn, insn.ops[1])
            if op == "blsi":
                result = op2("bvand", src, E.neg(src, bw), bw)
                carry = not_(E.is_zero(src, bw))
            elif op == "blsr":
                result = op2("bvand", src, op2("bvsub", src, bits(1, bw), bw), bw)
                carry = E.is_zero(src, bw)
            else:
                result = op2("bvxor", src, op2("bvsub", src, bits(1, bw), bw), bw)
                carry = E.is_zero(src, bw)
            result = self.flags_result(machine, state, result, bw)
            state.flags["CF"] = ctx.bind(carry, "Bool")
            state.flags["OF"] = "false"
            self.havoc(machine, state, "PF")
            self.set_gp(machine, state, insn.ops[0], result)
            return None
        if op == "bzhi":
            src = self.read(machine, state, path, insn, insn.ops[1])
            index = extract(7, 0, self.gp(state, insn.ops[2]))
            wide = zext(index, 8, bw)
            keep = op2("bvsub", op2("bvshl", bits(1, bw), wide, bw), bits(1, bw), bw)
            result = ite(f"(bvuge {index} {bits(bw, 8)})", src, op2("bvand", src, keep, bw))
            result = self.flags_result(machine, state, result, bw)
            state.flags["CF"] = ctx.bind(f"(bvuge {index} {bits(bw, 8)})", "Bool")
            state.flags["OF"] = "false"
            self.havoc(machine, state, "PF")
            self.set_gp(machine, state, insn.ops[0], result)
            return None
        if op == "mulx":
            src = self.read(machine, state, path, insn, insn.ops[2])
            rdx = extract(bw - 1, 0, state.regs["rdx"], 64)
            full = ctx.bind(op2("bvmul", zext(rdx, bw, 2 * bw), zext(src, bw, 2 * bw), 2 * bw),
                            f"(_ BitVec {2 * bw})")
            self.set_gp(machine, state, insn.ops[1], extract(bw - 1, 0, full))
            self.set_gp(machine, state, insn.ops[0], extract(2 * bw - 1, bw, full))
            return None
        if op in ("shld", "shrd"):
            raise Undecodable(op)
        if op == "push":
            value = self.read(machine, state, path, insn, insn.ops[0], 8)
            if insn.ops[0][0] == "imm":
                value = bits(insn.ops[0][1], 64)
            self.push(machine, state, path, value)
            return None
        if op == "pop":
            value = self.pop(machine, state, path)
            self.write(machine, state, path, insn, insn.ops[0], value)
            return None
        if op == "pushf":
            f = state.flags
            word = concat(bits(0, 52), E.bool_bv(f["OF"], 1), bits(0, 3), E.bool_bv(f["SF"], 1), E.bool_bv(f["ZF"], 1),
                          bits(0, 3), E.bool_bv(f["PF"], 1), bits(1, 1), E.bool_bv(f["CF"], 1))
            self.push(machine, state, path, ctx.bind(word))
            return None
        if op == "popf":
            word = ctx.bind(self.pop(machine, state, path))
            for name, position in (("CF", 0), ("PF", 2), ("ZF", 6), ("SF", 7), ("OF", 11)):
                state.flags[name] = ctx.bind(E.bit(word, position), "Bool")
            return None
        if op in ("xmov", "xmov_vex", "movd_in", "movd_out", "movq_low", "movq_store", "xxor", "vxor"):
            self.simd.move(machine, state, path, insn)
            return None
        if op == "vec":
            self.simd.step(machine, state, path, insn)
            return None
        if op in ("fscalar", "ucomis", "fma"):
            self.float_step(machine, state, path, insn)
            return None
        if op == "vzeroupper":
            self.simd.vzeroupper(machine, state)
            return None
        if op == "vzeroall":
            for number in range(16):
                self.simd.set(machine, state, number, bits(0, 128), 128, "vex")
            state.flags["YD"] = "false"
            return None
        if op == "jcc":
            taken = ctx.bind(and_(path.alive, self.cond(state, insn.cc)), "Bool")
            fall = ctx.bind(and_(path.alive, not_(self.cond(state, insn.cc))), "Bool")
            return [("goto", taken, insn.target, state), ("goto", fall, insn.next, state.copy())]
        if op == "jmp":
            return [("goto", path.alive, insn.target, state)]
        if op == "ud2":
            machine.trap(path, "true")
            return []
        if op == "ret":
            return self.ret(machine, state, path)
        if op == "call":
            return self.call(machine, program, state, path, insn)
        if op == "tail":
            function = self.obj.by_address.get(insn.target)
            if function is None:
                self.clean_upper(machine, state, path)
                name = self.obj.extern_name(insn.target) or f"{insn.target:#x}"
                if "panic" in name:
                    machine.trap(path, "true")
                    return []
                raise Unsupported("external_call", name)
            return [("tail", path.alive, self.program(function), state)]
        if op == "callr":
            raise Unsupported("indirect_unknown", "call through a register")
        if op == "jmpr":
            return self.jump_through(machine, program, state, path, insn)
        raise Undecodable(op)

    def alu(self, machine, state, path, insn):
        ctx = machine.ctx
        op = insn.op
        w = insn.width
        bw = 8 * w
        dst, src = insn.ops
        a = self.read(machine, state, path, insn, dst)
        if src[0] == "imm":
            b = bits(src[1], bw)
        else:
            b = self.read(machine, state, path, insn, src)
        if op in ("xor", "sub") and dst == src and dst[0] == "reg":
            result = bits(0, bw)
            state.flags.update({"CF": "false", "OF": "false", "ZF": "true", "SF": "false", "PF": "true"})
            self.write(machine, state, path, insn, dst, result)
            return None
        sort = f"(_ BitVec {bw})"
        if op in ("and", "or", "xor"):
            name = {"and": "bvand", "or": "bvor", "xor": "bvxor"}[op]
            result = ctx.bind(op2(name, a, b, bw), sort)
            self.flags_logic(machine, state, result, w)
        elif op in ("add", "adc"):
            carry_in = state.flags["CF"] if op == "adc" else "false"
            wide = op2("bvadd", op2("bvadd", zext(a, bw, bw + 1), zext(b, bw, bw + 1), bw + 1),
                       zext(E.bool_bv(carry_in, 1), 1, bw + 1), bw + 1)
            wide = ctx.bind(wide, f"(_ BitVec {bw + 1})")
            result = ctx.bind(extract(bw - 1, 0, wide), sort)
            state.flags["CF"] = ctx.bind(E.msb(wide, bw + 1), "Bool")
            sa, sb, sr = E.msb(a, bw), E.msb(b, bw), E.msb(result, bw)
            state.flags["OF"] = ctx.bind(and_(E.eq_(sa, sb), not_(E.eq_(sr, sa))), "Bool")
            self.flags_result(machine, state, result, bw)
        else:
            borrow_in = state.flags["CF"] if op == "sbb" else "false"
            result = op2("bvsub", a, b, bw)
            if op == "sbb":
                result = op2("bvsub", result, zext(E.bool_bv(borrow_in, 1), 1, bw), bw)
                carry = f"(bvult {zext(a, bw, bw + 1)} (bvadd {zext(b, bw, bw + 1)} {zext(E.bool_bv(borrow_in, 1), 1, bw + 1)}))"
            else:
                carry = op2("bvult", a, b, bw)
            result = ctx.bind(result, sort)
            state.flags["CF"] = ctx.bind(carry, "Bool")
            sa, sb, sr = E.msb(a, bw), E.msb(b, bw), E.msb(result, bw)
            state.flags["OF"] = ctx.bind(and_(not_(E.eq_(sa, sb)), not_(E.eq_(sr, sa))), "Bool")
            self.flags_result(machine, state, result, bw)
            if op != "sbb":
                f = state.flags
                E.record_compare((f["CF"], f["ZF"], f["SF"], f["OF"]), a, b, bw)
        if op != "cmp":
            if bw == 64 and op in ("add", "sub") and a in ctx.prov and b not in ctx.prov:
                ctx.prov[result] = ctx.prov[a]
            elif bw == 64 and op == "add" and b in ctx.prov and a not in ctx.prov:
                ctx.prov[result] = ctx.prov[b]
            self.write(machine, state, path, insn, dst, result)
        return None

    def shift(self, machine, state, path, insn):
        ctx = machine.ctx
        op = insn.op
        w = insn.width
        bw = 8 * w
        dst, amount_operand = insn.ops
        value = self.read(machine, state, path, insn, dst)
        limit = 63 if w == 8 else 31
        if amount_operand[0] == "imm":
            amount = amount_operand[1] & limit
            if amount == 0:
                return None
            count = bits(amount, bw)
            constant = amount
        else:
            raw = op2("bvand", extract(7, 0, state.regs["rcx"]), bits(limit, 8), 8)
            count = zext(raw, 8, bw)
            constant = None
        sort = f"(_ BitVec {bw})"
        nonzero = "true" if constant is not None else ctx.bind(not_(E.is_zero(count, bw)), "Bool")
        if op in ("rol", "ror"):
            reduced = op2("bvurem", count, bits(bw, bw), bw)
            if op == "rol":
                result = E.rotate_right(value, op2("bvurem", op2("bvsub", bits(bw, bw), reduced, bw), bits(bw, bw), bw), bw)
                carry = f"(= ((_ extract 0 0) {result}) #b1)"
            else:
                result = E.rotate_right(value, reduced, bw)
                carry = E.msb(result, bw)
            second = carry if op == "rol" else f"(= ((_ extract {bw - 2} {bw - 2}) {result}) #b1)"
            overflow = not_(E.eq_(E.msb(result, bw), second))
            result = ctx.bind(result, sort)
            state.flags["CF"] = ctx.bind(ite(nonzero, carry, state.flags["CF"]), "Bool")
            if constant == 1:
                state.flags["OF"] = ctx.bind(overflow, "Bool")
            else:
                fresh = ctx.fresh("Bool", "u")
                state.flags["OF"] = ctx.bind(ite(nonzero, fresh, state.flags["OF"]), "Bool")
            self.write(machine, state, path, insn, dst, result)
            return None
        name = {"shl": "bvshl", "shr": "bvlshr", "sar": "bvashr"}[op]
        result = ctx.bind(op2(name, value, count, bw), sort)
        if op == "shl":
            out = op2("bvshl", value, op2("bvsub", count, bits(1, bw), bw), bw)
            carry = E.msb(out, bw)
            overflow = not_(E.eq_(E.msb(result, bw), carry))
        else:
            out = op2("bvlshr" if op == "shr" else "bvashr", value, op2("bvsub", count, bits(1, bw), bw), bw)
            carry = f"(= ((_ extract 0 0) {out}) #b1)" if E.num(out) is None else \
                ("true" if E.num(out) & 1 else "false")
            overflow = E.msb(value, bw) if op == "shr" else "false"
        old = dict(state.flags)
        self.flags_result(machine, state, result, bw)
        new_cf = carry
        new_of = overflow if constant == 1 else ctx.fresh("Bool", "u")
        state.flags["CF"] = ctx.bind(ite(nonzero, new_cf, old["CF"]), "Bool")
        state.flags["OF"] = ctx.bind(ite(nonzero, new_of, old["OF"]), "Bool")
        if constant is None:
            for flag in ("ZF", "SF", "PF"):
                state.flags[flag] = ctx.bind(ite(nonzero, state.flags[flag], old[flag]), "Bool")
        self.write(machine, state, path, insn, dst, result)
        return None

    def wide_multiply(self, machine, state, path, insn):
        ctx = machine.ctx
        w = insn.width
        bw = 8 * w
        src = self.read(machine, state, path, insn, insn.ops[0])
        rax = extract(bw - 1, 0, state.regs["rax"], 64)
        ext = zext if insn.op == "mul" else sext
        full = ctx.bind(op2("bvmul", ext(rax, bw, 2 * bw), ext(src, bw, 2 * bw), 2 * bw), f"(_ BitVec {2 * bw})")
        low = ctx.bind(extract(bw - 1, 0, full), f"(_ BitVec {bw})")
        high = ctx.bind(extract(2 * bw - 1, bw, full), f"(_ BitVec {bw})")
        if insn.op == "mul":
            overflow = not_(E.is_zero(high, bw))
        else:
            overflow = not_(op2("=", full, sext(low, bw, 2 * bw), 2 * bw))
        overflow = ctx.bind(overflow, "Bool")
        if w == 1:
            self.set_gp(machine, state, reg(0, 2), concat(high, low))
        else:
            self.set_gp(machine, state, reg(0, w), low)
            self.set_gp(machine, state, reg(2, w), high)
        state.flags["CF"] = overflow
        state.flags["OF"] = overflow
        self.havoc(machine, state, "ZF", "SF", "PF")
        state.extra.pop("sign_of", None)
        return None

    def divide(self, machine, state, path, insn):
        ctx = machine.ctx
        w = insn.width
        bw = 8 * w
        if w == 1:
            raise Undecodable("8-bit division")
        divisor = self.read(machine, state, path, insn, insn.ops[0])
        low = extract(bw - 1, 0, state.regs["rax"], 64)
        high = extract(bw - 1, 0, state.regs["rdx"], 64)
        sort = f"(_ BitVec {bw})"
        zero = E.is_zero(divisor, bw)
        if insn.op == "div":
            if E.num(high) == 0:
                quotient = op2("bvudiv", low, divisor, bw)
                remainder = op2("bvurem", low, divisor, bw)
                fault = zero
            else:
                wide = concat(high, low)
                d2 = zext(divisor, bw, 2 * bw)
                q2 = ctx.bind(f"(bvudiv {wide} {d2})", f"(_ BitVec {2 * bw})")
                quotient = extract(bw - 1, 0, q2)
                remainder = extract(bw - 1, 0, f"(bvurem {wide} {d2})")
                fault = or_(zero, f"(bvuge {high} {divisor})")
        else:
            sign = state.extra.get("sign_of")
            minimum = bits(1 << (bw - 1), bw)
            if sign is not None and sign[0] == high and sign[1] == low:
                quotient = f"(bvsdiv {low} {divisor})"
                remainder = f"(bvsrem {low} {divisor})"
                fault = or_(zero, and_(op2("=", low, minimum, bw), op2("=", divisor, bits(-1, bw), bw)))
            else:
                wide = concat(high, low)
                d2 = sext(divisor, bw, 2 * bw)
                q2 = ctx.bind(f"(bvsdiv {wide} {d2})", f"(_ BitVec {2 * bw})")
                quotient = extract(bw - 1, 0, q2)
                remainder = extract(bw - 1, 0, f"(bvsrem {wide} {d2})")
                fault = or_(zero, not_(f"(= {q2} {sext(quotient, bw, 2 * bw)})"))
        machine.trap(path, ctx.bind(fault, "Bool"))
        self.set_gp(machine, state, reg(0, w), ctx.bind(quotient, sort))
        self.set_gp(machine, state, reg(2, w), ctx.bind(remainder, sort))
        self.havoc(machine, state, *FLAGS)
        state.extra.pop("sign_of", None)
        return None

    def push(self, machine, state, path, value):
        sp = machine.ctx.sub(state.regs["rsp"], bits(8, 64))
        state.regs["rsp"] = sp
        self.store(machine, state, path, sp, value, 8)

    def pop(self, machine, state, path):
        sp = state.regs["rsp"]
        value = self.load(machine, state, path, sp, 8)
        state.regs["rsp"] = machine.ctx.add(sp, bits(8, 64))
        return value

    def clean_upper(self, machine, state, path):
        machine.violate(path, state.flags.get("YD", "false"))

    def ret(self, machine, state, path):
        self.clean_upper(machine, state, path)
        expected = machine.returns_to[-1]
        popped = self.pop(machine, state, path)
        machine.violate(path, not_(op2("=", popped, bits(expected, 64), 64)))
        return [("ret", path.alive, state)]

    def call(self, machine, program, state, path, insn):
        target = insn.target
        sp = E.num(state.regs["rsp"])
        if sp is not None and sp % 16 != 0:
            machine.violate(path, "true")
        function = self.obj.by_address.get(target)
        if function is None:
            self.clean_upper(machine, state, path)
            name = self.obj.extern_name(target) or f"{target:#x}"
            if "panic" in name:
                machine.trap(path, "true")
                return []
            return self.external(machine, state, path, insn, name)
        marker = 0x7E00000000000000 + insn.addr % (1 << 48)
        self.push(machine, state, path, bits(marker, 64))
        callee = self.program(function)
        return [("call", path.alive, callee, insn.next, state, marker)]

    def after_call(self, machine, state, edge):
        return state

    def scalar(self, machine, state, path, insn, operand, width):
        if operand[0] == "xmm":
            return self.simd.get(state, operand[1], width)
        if operand[0] == "reg":
            return self.gp(state, operand)
        return self.load(machine, state, path, self.address(machine, state, insn, operand), operand[5])

    def float_step(self, machine, state, path, insn):
        ctx = machine.ctx
        floats = theory(ctx.query)
        width = 8 * insn.width
        if insn.op == "ucomis":
            a = self.simd.get(state, insn.ops[0][1], width)
            b = self.scalar(machine, state, path, insn, insn.ops[1], width)
            for name, value in ucomis_flags(floats, a, b, width).items():
                state.flags[name] = ctx.bind(value, "Bool")
            state.extra.pop("sign_of", None)
            return
        if insn.op == "fma":
            order, dst, second, third = insn.ops
            x = self.simd.get(state, dst[1], width)
            y = self.simd.get(state, second[1], width)
            z = self.scalar(machine, state, path, insn, third, width)
            terms = {"132": (x, z, y), "213": (y, x, z), "231": (y, z, x)}[order]
            self.float_write(machine, state, insn, dst, dst, floats.fma(*terms, width), width)
            return
        kind, dst, first, source = insn.ops
        result_width = width
        if kind == "merge":
            value = self.simd.get(state, source[1], width)
        elif kind == "cvtsi":
            size = source[2] if source[0] == "reg" else source[5]
            integer = self.scalar(machine, state, path, insn, source, 8 * size)
            value = floats.from_signed(sext(integer, 8 * size, 64), width)
        elif kind == "cvt":
            source_width = 64 if width == 64 else 32
            result_width = 32 if width == 64 else 64
            value = floats.resize(self.scalar(machine, state, path, insn, source, source_width), source_width,
                                  result_width)
        elif kind == "sqrt":
            value = floats.unary("sqrt", self.scalar(machine, state, path, insn, source, width), width)
        else:
            a = self.simd.get(state, first[1], width)
            b = self.scalar(machine, state, path, insn, source, width)
            value = floats.arithmetic(kind, a, b, width)
        self.float_write(machine, state, insn, dst, first, value, result_width)

    def float_write(self, machine, state, insn, dst, first, value, width):
        value = machine.ctx.bind(value, f"(_ BitVec {width})")
        if not insn.vex:
            self.simd.legacy_set(machine, state, dst[1], value, width)
            return
        merged = concat(extract(127, width, self.simd.get(state, first[1], 128)), value)
        self.simd.set(machine, state, dst[1], merged, 128, "vex")

    def c_args(self, signature):
        places = []
        ints = floats = 0
        for position, ty in enumerate(signature.params):
            is_float = ty[0] == "float"
            if self.windows:
                index, limit = position, 4
            else:
                index, limit = (floats, 8) if is_float else (ints, 6)
            if index >= limit:
                raise Unsupported("unsupported_abi", f"{signature.name} takes stack arguments")
            places.append(f"xmm{index}" if is_float else (WIN64_INT if self.windows else SYSV_INT)[index])
            if is_float:
                floats += 1
            else:
                ints += 1
        return places

    def external(self, machine, state, path, insn, name):
        ctx = machine.ctx
        signature = self.opaque.lookup(name) if self.opaque is not None else None
        found = libm(name)
        if signature is None and found is None:
            raise Unsupported("external_call", name)
        if signature is not None and WORLD not in state.regs:
            raise Unsupported("external_call", f"{name} without a call trace")
        outputs = {}
        if signature is None:
            kind, width = found
            values = [self.simd.get(state, i, width) for i in range(3 if kind == "fma" else 1)]
            outputs["xmm0"] = (pure(ctx.query, kind, width, values), width)
        else:
            values = [extract(ty[1] - 1, 0, state.regs[place], self.vector_bits if place.startswith("xmm") else 64)
                      for place, ty in zip(self.c_args(signature), signature.params)]
            result, world = self.opaque.call(signature, state.regs[WORLD], values)
            state.regs[WORLD] = world
            if result is not None:
                width = signature.ret[1]
                outputs["xmm0" if signature.ret[0] == "float" else "rax"] = (result, width)
        self.push(machine, state, path, ctx.fresh("(_ BitVec 64)", "ret"))
        state.regs["rsp"] = ctx.add(state.regs["rsp"], bits(8, 64))
        if self.windows:
            for offset in range(0, 32, 8):
                self.store(machine, state, path, ctx.add(state.regs["rsp"], bits(offset, 64)),
                           ctx.fresh("(_ BitVec 64)", "home"), 8)
        for name in WIN64_VOLATILE if self.windows else SYSV_VOLATILE:
            state.regs[name] = ctx.fresh("(_ BitVec 64)", "c")
        for number in range(32 if self.vector_bits == 512 else 16):
            name = f"xmm{number}"
            if self.windows and 6 <= number <= 15:
                if self.vector_bits > 128:
                    high = ctx.fresh(f"(_ BitVec {self.vector_bits - 128})", "c")
                    state.regs[name] = ctx.bind(concat(high, extract(127, 0, state.regs[name])), self.sort(name))
                continue
            state.regs[name] = ctx.fresh(self.sort(name), "c")
        for name, (value, width) in outputs.items():
            total = self.vector_bits if name.startswith("xmm") else 64
            if width < total:
                value = concat(ctx.fresh(f"(_ BitVec {total - width})", "c"), value)
            state.regs[name] = ctx.bind(value, self.sort(name))
        for flag in FLAGS:
            state.flags[flag] = ctx.fresh("Bool", "u")
        state.flags["YD"] = "false"
        state.extra.pop("sign_of", None)
        return [("goto", path.alive, insn.next, state)]

    def jump_through(self, machine, program, state, path, insn):
        operand = insn.ops[0]
        target = self.read(machine, state, path, insn, operand)
        block = program.blocks[next(k for k, b in program.blocks.items() if b.insns[-1] is insn)]
        edges = []
        hits = []
        for candidate in block.table:
            hit = op2("=", target, bits(candidate, 64), 64)
            hits.append(hit)
            edges.append(("goto", machine.ctx.bind(and_(path.alive, hit), "Bool"), candidate, state.copy()))
        machine.violate(path, not_(or_(*hits)))
        edges.append(("stuck", machine.ctx.bind(and_(path.alive, not_(or_(*hits))), "Bool")))
        return edges
