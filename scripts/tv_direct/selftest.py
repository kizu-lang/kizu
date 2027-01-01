import re
from dataclasses import replace

from .engine import Unsupported
from .obj_reader import parse
from .ssa import tv
from .runner import CORPUS, TARGETS, MirStage, ObjStage, check_stage, mangle
from .x86_64_lift import X86Lifter
from .arm64_lift import Arm64Lifter

LEVEL = "opt"
ARM_NOP = 0xD503201F
SIGNED_X86 = {0xC: 0x2, 0xD: 0x3, 0xE: 0x6, 0xF: 0x7}
SIGNED_ARM = {0xB: 0x3, 0xA: 0x2, 0xD: 0x9, 0xC: 0x8}
MOV = re.compile(r"^\s+Mov rd=(\w+) rn=(\w+)$")
CSEL = re.compile(r"^(\s+)CSel rd=(\w+) rn=(\w+) ")


def target(short, cpu="baseline"):
    return replace(next(t for t in TARGETS if t.short == short), cpu=cpu)


def instructions(obj, target, name):
    function = obj.functions[mangle(name).lstrip("_")]
    section = obj.sections[function.section]
    lifter = Arm64Lifter(obj, target.darwin) if target.arm else X86Lifter(obj, target.windows, target.vector_bits)
    out = []
    at = function.start
    while at < function.end:
        try:
            insn = lifter.fetch(section.base + at)
        except Unsupported:
            break
        size = 4 if target.arm else insn.length
        out.append((at, size, insn))
        at += size
    return section.data, out


def word_at(data, at):
    return int.from_bytes(data[at:at + 4], "little")


def put_word(data, at, word):
    data[at:at + 4] = word.to_bytes(4, "little")


def signed_condition(data, insns, arm):
    for at, size, insn in insns:
        if arm:
            word = word_at(data, at)
            if insn.op == "bcond" and word & 0xF in SIGNED_ARM:
                put_word(data, at, (word & ~0xF) | SIGNED_ARM[word & 0xF])
                return True
            cc = (word >> 12) & 0xF
            if insn.op == "csel" and cc in SIGNED_ARM:
                put_word(data, at, (word & ~(0xF << 12)) | (SIGNED_ARM[cc] << 12))
                return True
        elif insn.op == "cmov" and insn.cc in SIGNED_X86:
            for i in range(at, at + size - 1):
                if data[i] == 0x0F and data[i + 1] & 0xF0 == 0x40:
                    data[i + 1] = 0x40 | SIGNED_X86[insn.cc]
                    return True
    return False


def vzeroupper_before_ret(data, insns, arm):
    want = bytes.fromhex("c5f877")
    for idx, (at, size, insn) in enumerate(insns):
        if data[at:at + size] != want:
            continue
        for _, _, later in insns[idx + 1:idx + 6]:
            if later.op == "ret":
                return nop_x86(data, at, size)
            if later.op in ("call", "jmp", "ud2"):
                break
    return False


def nop_x86(data, at, size):
    data[at:at + size] = bytes([0x90] * size)
    return True


def first(predicate, edit):
    def mutate(data, insns, arm):
        for at, size, insn in insns:
            if predicate(data, at, size, insn):
                return edit(data, at, size, insn)
        return False
    return mutate


def last(predicate, edit):
    def mutate(data, insns, arm):
        return first(predicate, edit)(data, list(reversed(insns)), arm)
    return mutate


def nop_insn(data, at, size, insn):
    if size == 4 and isinstance(getattr(insn, "word", None), int):
        put_word(data, at, ARM_NOP)
        return True
    return nop_x86(data, at, size)


def pops(number):
    return lambda data, at, size, insn: insn.op == "pop" and insn.ops[0] == ("reg", number, 8, False)


def is_test(data, at, size, insn):
    return insn.op == "test" and insn.ops[0] == insn.ops[1]


def restores_saved(data, at, size, insn):
    word = word_at(data, at)
    if insn.op == "ldstp" and word & (1 << 22) and 19 <= word & 0x1F <= 28 and (word >> 23) & 3 == 2:
        return True
    return (word & 0xFFC003E0) == 0xF94003E0 and 19 <= (word & 0x1F) <= 28


def x86_reload(data, at, size, insn):
    return insn.op == "mov" and insn.ops[0][0] == "reg" and insn.ops[1][0] == "mem" and insn.ops[1][1] == 4


def x86_sign_extend(data, at, size, insn):
    return insn.op == "movsx"


def zero_extend_x86(data, at, size, insn):
    for i in range(at, at + size):
        if data[i] == 0x0F and data[i + 1] in (0xBE, 0xBF):
            data[i + 1] -= 0x08
            return True
        if data[i] == 0x63:
            if i > at and data[i - 1] & 0xF0 == 0x40:
                data[i - 1] &= ~0x08
            data[i] = 0x8B
            return True
    return False


def arm_sign_extend(data, at, size, insn):
    word = word_at(data, at)
    return word & 0xFFFF0000 == 0x93400000 and (word >> 10) & 0x3F in (7, 15, 31)


def zero_extend_arm(data, at, size, insn):
    word = word_at(data, at)
    if (word >> 10) & 0x3F == 31:
        put_word(data, at, 0x2A0003E0 | (((word >> 5) & 0x1F) << 16) | (word & 0x1F))
    else:
        put_word(data, at, word | (1 << 30))
    return True


def is_cbz(data, at, size, insn):
    return insn.op == "cbz"


def min_guard(data, insns, arm):
    for (at, size, insn), (next_at, next_size, jump) in zip(insns, insns[1:]):
        compare = data[at:at + size]
        if compare[-1] == 0xFF and 0x83 in compare and jump.op == "jcc" and jump.cc == 5:
            if data[next_at] == 0x75:
                data[next_at] = 0xEB
            else:
                data[next_at:next_at + 2] = bytes([0x90, 0xE9])
            return True
    return False


def frame_release(data, at, size, insn):
    raw = data[at:at + size]
    return size >= 4 and raw[0] == 0x48 and raw[1] in (0x81, 0x83) and raw[2] == 0xC4


def release_more_x86(data, at, size, insn):
    if data[at + 1] == 0x83 and data[at + 3] < 0x78:
        data[at + 3] += 8
    else:
        value = int.from_bytes(data[at + 3:at + 7], "little") + 8
        data[at + 3:at + 7] = value.to_bytes(4, "little")
    return True


def arm_frame_release(data, at, size, insn):
    word = word_at(data, at)
    return word & 0xFFC003E0 == 0xA8C003E0


def release_more_arm(data, at, size, insn):
    word = word_at(data, at)
    imm = ((word >> 15) & 0x7F) + 1
    put_word(data, at, (word & ~(0x7F << 15)) | ((imm & 0x7F) << 15))
    return True


def drop_clamp(lines):
    for i in range(len(lines) - 1):
        clamp = CSEL.match(lines[i + 1])
        if "CmpImm" in lines[i] and "imm=64" in lines[i] and clamp:
            return lines[:i + 1] + [f"{clamp.group(1)}Mov rd={clamp.group(2)} rn={clamp.group(3)}"] + lines[i + 2:]
    return None


def sequential_swap(lines):
    for i in range(len(lines) - 2):
        a, b, c = (MOV.match(line) for line in lines[i:i + 3])
        if a and b and c and b.group(1) == a.group(2) and c.group(1) == b.group(2) and c.group(2) == a.group(1):
            indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
            return lines[:i] + [lines[i + 1], f"{indent}Mov rd={c.group(1)} rn={b.group(1)}"] + lines[i + 3:]
    return None


def bytes_are(pattern):
    code = bytes.fromhex(pattern)
    return lambda data, at, size, insn: bytes(data[at:at + size]) == code


def write_bytes(pattern):
    code = bytes.fromhex(pattern)

    def edit(data, at, size, insn):
        data[at:at + len(code)] = code
        return True
    return edit


def arm_word(mask, value):
    return lambda data, at, size, insn: word_at(data, at) & mask == value


def arm_edit(change):
    def edit(data, at, size, insn):
        put_word(data, at, change(word_at(data, at)))
        return True
    return edit


def ushr_by_three(word):
    return word + (1 << 16)


def store_high_half_further(word):
    return word + (1 << 10)


def load_pair_into_base(word):
    return word & ~0x1F


def zero_move(data, at, size, insn):
    code = bytes(data[at:at + size])
    body = code[1:] if code[:1] == b"\x41" else code
    return len(body) == 5 and 0xB8 <= body[0] <= 0xBF and body[1:] == bytes(4)


def zero_by_xor(data, at, size, insn):
    number = data[at + size - 5] - 0xB8
    rex = b"\x45" if size == 6 else b""
    code = rex + bytes([0x31, 0xC0 | (number << 3) | number])
    data[at:at + size] = code + bytes([0x90] * (size - len(code)))
    return True


def compare_as_test(word):
    rm = (word >> 16) & 0x1F
    return 0xEA000000 | (rm << 16) | (rm << 5) | 0x1F


def table_bound_below(data, insns, arm):
    for at, size, insn in insns:
        if arm and insn.op == "bcond" and word_at(data, at) & 0xF == 0x8:
            put_word(data, at, (word_at(data, at) & ~0xF) | 0x3)
            return True
        if not arm and insn.op == "jcc" and insn.cc == 7:
            if data[at] == 0x77:
                data[at] = 0x72
            else:
                data[at + 1] = 0x82
            return True
    return False


def abs_by_andq(data, insns, arm):
    for index in range(len(insns) - 3):
        window = insns[index:index + 4]
        (at, _, load), (_, _, mask), (_, _, apply), (_, _, store) = window
        if load.op != "movd_in" or mask.op != "xmov" or apply.op != "vec" or store.op != "movd_out":
            continue
        if apply.ops[0].kind != "and" or mask.ops[1][:2] != ("mem", "rip"):
            continue
        number = load.ops[1][1]
        span = sum(size for _, size, _ in window)
        code = bytes.fromhex("48b8ffffffffffffff7f")
        code += bytes([0x48 | (number >> 3) << 2, 0x21, 0xC0 | (number & 7) << 3])
        code += bytes([0x48 | number >> 3, 0x89, 0xC0 | (number & 7)])
        if len(code) > span:
            return False
        data[at:at + span] = code + bytes([0x90] * (span - len(code)))
        return True
    return False


def x86_float_reload(data, at, size, insn):
    return insn.op == "xmov_vex" and insn.ops[0][0] == "xmm" and insn.ops[1][:2] == ("mem", 4)


def fma_operand_overwritten(data, insns, arm):
    for index, (_, _, fma) in enumerate(insns):
        if fma.op != "fma" or fma.ops[0] != "231":
            continue
        accumulator, multiplicand = fma.ops[1][1], fma.ops[2][1]
        for at, size, load in reversed(insns[:index]):
            if load.op != "xmov_vex" or load.ops[0] != ("xmm", accumulator):
                continue
            if data[at] != 0xC5 or accumulator >> 3 != multiplicand >> 3:
                return False
            data[at + 3] = (data[at + 3] & ~0x38) | (multiplicand & 7) << 3
            return True
    return False


def fma_zero_overwritten(data, insns, arm):
    for (at, _, zero), (_, _, fma) in zip(insns, insns[1:]):
        word = word_at(data, at)
        if word & 0xFFFFFFE0 != 0x9E6703E0 or fma.op != "fmadd":
            continue
        rn = (word_at(data, at + 4) >> 5) & 0x1F
        put_word(data, at, 0x1E604000 | rn << 5 | (word & 0x1F))
        return True
    return False


def obj_bug(short, name, mutate, source="cases", cpu="baseline"):
    return ("obj", short, name, mutate, source, cpu)


def mir_bug(short, name, edit):
    return ("mir", short, name, edit, "cases", "baseline")


def before_return(*instructions):
    def edit(lines):
        out = []
        for line in lines:
            if line.strip() == "-> Return":
                out.extend("    " + inst for inst in instructions)
            out.append(line)
        return out if out != lines else None
    return edit


def stack_argument(offset, replacement):
    def edit(lines):
        for i, line in enumerate(lines):
            found = re.fullmatch(r"    Load rd=(r\d+) rn=inarg(?: imm=(\d+))?(?: width=8)?", line)
            if found and int(found[2] or 0) == offset:
                return lines[:i] + ["    " + replacement.format(rd=found[1])] + lines[i + 1:]
        return None
    return edit


def abi_bug(short, name, edit):
    return [("mir", short, name, edit, "abi_aggregate", "baseline")]


ABI_TESTS = [
    ("lost fourth return word", abi_bug("aarch64-linux", "fourth", before_return("MovImm rd=r3"))),
    ("exchanged second and third return words", abi_bug("x86_64-linux", "rotate", before_return(
        "Mov rd=r16 rn=r1", "Mov rd=r1 rn=r2", "Mov rd=r2 rn=r16"))),
    ("truncated final partial word", abi_bug("aarch64-darwin", "partial", before_return(
        "AndImm rd=r0 rn=r0 imm=65535"))),
    ("Win64 stack argument shifted by shadow space", abi_bug("x86_64-windows", "fifth", stack_argument(
        0, "Load rd={rd} rn=inarg imm=32"))),
    ("SysV ninth argument aliases hidden result", abi_bug("x86_64-linux", "hidden", stack_argument(
        16, "Mov rd={rd} rn=r8"))),
    ("misplaced error success payload", abi_bug("aarch64-linux", "checked", before_return(
        "Mov rd=r1 rn=r2", "Mov rd=r2 rn=r3"))),
]


def read_past_tail(lines):
    return lines[:2] + ["    Load rd=r16 rn=r0 width=8"] + lines[2:]


SELF_TESTS = ABI_TESTS + [
    ("wide read past aggregate tail", abi_bug("aarch64-linux", "byte_pair", read_past_tail)),
    ("signed condition read as unsigned", [
        obj_bug("x86_64-linux", "clamp_add", signed_condition),
        obj_bug("aarch64-linux", "clamp_add", signed_condition),
    ]),
    ("stale ZF after a dropped testq", [
        obj_bug("x86_64-linux", "first_or_zero", first(is_test, nop_insn)),
    ]),
    ("callee-saved register not restored", [
        obj_bug("x86_64-linux", "many9", first(pops(12), nop_insn)),
        obj_bug("x86_64-windows", "many11", first(pops(6), nop_insn)),
        obj_bug("aarch64-linux", "pressure", first(restores_saved, nop_insn)),
    ]),
    ("spill reload dropped", [
        obj_bug("x86_64-linux", "pressure", last(x86_reload, nop_insn)),
        obj_bug("x86_64-windows", "pressure", last(x86_reload, nop_insn)),
    ]),
    ("sign extension done as zero extension", [
        obj_bug("x86_64-linux", "narrow_add", first(x86_sign_extend, zero_extend_x86)),
        obj_bug("x86_64-windows", "divide_i8", first(x86_sign_extend, zero_extend_x86)),
        obj_bug("aarch64-linux", "narrow_add", first(arm_sign_extend, zero_extend_arm)),
        obj_bug("aarch64-darwin", "narrow_mul", last(arm_sign_extend, zero_extend_arm)),
    ]),
    ("cbz divisor guard dropped", [
        obj_bug("aarch64-linux", "divide_raw", first(is_cbz, nop_insn)),
        obj_bug("aarch64-darwin", "divide_raw", first(is_cbz, nop_insn)),
    ]),
    ("idivq MIN/-1 guard bypassed", [
        obj_bug("x86_64-linux", "divide_raw", min_guard),
        obj_bug("x86_64-windows", "divide_raw", min_guard),
    ]),
    ("variable shift clamp removed", [
        mir_bug("x86_64-windows", "shl_var", drop_clamp),
        mir_bug("aarch64-linux", "shl_var", drop_clamp),
    ]),
    ("parallel copy swap sequentialized", [
        mir_bug("x86_64-linux", "mk_pair", sequential_swap),
        mir_bug("aarch64-darwin", "mk_pair", sequential_swap),
    ]),
    ("epilogue releases 8 bytes too many", [
        obj_bug("x86_64-windows", "pressure", last(frame_release, release_more_x86)),
        obj_bug("aarch64-linux", "pressure", last(arm_frame_release, release_more_arm)),
    ]),
    ("vzeroupper dropped before ret", [
        obj_bug("x86_64-linux", "nibble32", vzeroupper_before_ret, "simd_wide", "x86-64-v3"),
        obj_bug("x86_64-linux", "spaces32", vzeroupper_before_ret, "simd_wide", "x86-64-v3"),
    ]),
    ("pshufb/tbl index mask corrupted", [
        obj_bug("x86_64-linux", "nibble32", first(bytes_are("c44135dbc0"), nop_insn), "simd_wide", "x86-64-v3"),
        obj_bug("aarch64-linux", "lanes_nibble", first(arm_word(0xFFFFFC00, 0x6F0C0400), arm_edit(ushr_by_three)),
                "simd"),
    ]),
    ("word-pair copy high half shifted by +8", [
        obj_bug("x86_64-linux", "nibble32", first(bytes_are("48897908"), write_bytes("48897910")), "simd_wide",
                "x86-64-v3"),
        obj_bug("aarch64-linux", "lanes_nibble", first(arm_word(0xFFFFFC00, 0xF9000400), arm_edit(store_high_half_further)),
                "simd"),
    ]),
    ("ldp overwrites its base register", [
        obj_bug("aarch64-linux", "swap_halves", first(arm_word(0xFFC00000, 0xA9400000), arm_edit(load_pair_into_base)),
                "peephole"),
        obj_bug("aarch64-darwin", "swap_halves", first(arm_word(0xFFC00000, 0xA9400000), arm_edit(load_pair_into_base)),
                "peephole"),
    ]),
    ("carry chain flags clobbered", [
        obj_bug("x86_64-linux", "add3", first(zero_move, zero_by_xor), "peephole"),
        obj_bug("x86_64-windows", "sub3", first(zero_move, zero_by_xor), "peephole"),
        obj_bug("aarch64-linux", "sub3", first(arm_word(0xFFE0FFFF, 0xEB0003FF), arm_edit(compare_as_test)), "peephole"),
    ]),
    ("jump-table bound after a float compare tested below", [
        obj_bug("x86_64-linux", "compare_then_table", table_bound_below, "floats"),
        obj_bug("x86_64-windows", "compare_then_table", table_bound_below, "floats"),
        obj_bug("aarch64-linux", "compare_then_table", table_bound_below, "floats"),
    ]),
    ("float abs done with a flag-setting andq", [
        obj_bug("x86_64-linux", "abs_keeps_flags", abs_by_andq, "floats"),
    ]),
    ("float spill reload dropped", [
        obj_bug("x86_64-linux", "spilled_literal_add", last(x86_float_reload, nop_insn), "floats", "x86-64-v3"),
    ]),
    ("fma operand register overwritten", [
        obj_bug("x86_64-linux", "spilled_fma", fma_operand_overwritten, "floats", "x86-64-v3"),
        obj_bug("aarch64-linux", "spilled_fma_zero", fma_zero_overwritten, "floats"),
    ]),
]


def edit_mir(text, name, edit):
    lines = text.splitlines()
    head = f"fn {mangle(name)} "
    start = next((i for i, line in enumerate(lines) if line.startswith(head)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("fn ")), len(lines))
    body = edit(lines[start:end])
    if body is None:
        return None
    return "\n".join(lines[:start] + body + lines[end:]) + "\n"


def corpus(source):
    return CORPUS / f"{source}.kizu"


def broken_stage(build, bug):
    layer, short, name, mutate, source, cpu = bug
    source = corpus(source)
    t = target(short, cpu)
    text = build.mir(source, LEVEL, t)
    if layer == "mir":
        edited = edit_mir(text, name, mutate)
        return None if edited is None else MirStage(t, edited)
    obj = parse(build.obj(source, LEVEL, t))
    data, insns = instructions(obj, t, name)
    if not mutate(data, insns, t.arm):
        return None
    return ObjStage(t, obj, MirStage(t, text))


def run_bug(solver, build, steps, bug):
    layer, short, name, _, source, cpu = bug
    stage = broken_stage(build, bug)
    where = f"{name} [{target(short, cpu).name}/{layer}]"
    if stage is None:
        return False, f"{where}: nothing to mutate"
    report = check_stage(solver, build.ssa(corpus(source), LEVEL, target(short, cpu)), stage, steps, f"{short}/{layer}",
                         names={name})
    if report.refuted:
        return True, f"{where}: {report.refuted[0][1]}"
    detail = "; ".join(f"{reason} {text}" for _, reason, text in report.skipped) or \
        "; ".join(text for _, text in report.unknown) or "proved equivalent"
    return False, f"{where}: {detail}"


def self_test(solver, build, steps):
    if not tv.budget_holds():
        print(f"tv-direct self-test: a doubling term is not stopped at the {tv.QUERY_BYTES} byte query budget")
        return False
    caught = 0
    for title, bugs in SELF_TESTS:
        results = [run_bug(solver, build, steps, bug) for bug in bugs]
        hit = all(found for found, _ in results)
        caught += hit
        print(f"  {'caught' if hit else 'MISSED':<7} {title}")
        for found, detail in results:
            if not hit or not found:
                print(f"            {'ok' if found else 'missed'} {detail}")
    print(f"tv-direct self-test: {caught}/{len(SELF_TESTS)} injected bugs caught")
    if not solver.capped():
        print(f"tv-direct self-test: z3 runs without the {tv.z3_memory_mb()} MB memory cap")
        return False
    return caught == len(SELF_TESTS)
