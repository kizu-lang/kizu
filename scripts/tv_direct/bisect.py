import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .ssa import tv, ROOT
from .obj_reader import parse
from .runner import TARGETS, Build, MirStage, ObjStage, Solver, check_stage, mangle

DESCRIPTION = (
    "Name the step that breaks a function: the optimizer pass whose SSA output stops being equivalent to the "
    "lowered SSA, else Direct MIR instruction selection, else register allocation, else machine code encoding. "
    "The pass and selection snapshots come from the white-box compiler test `kizu test --filter tv_bisect compiler`."
)
SAMPLE_FUNCTION = "pick"
INJECTED = re.compile(r"binary\.\+ ")


def snapshots(kizu, source, workdir):
    out = Path(workdir) / "passes"
    env = dict(os.environ, KIZU_TV_BISECT_OUT=str(out), KIZU_LIB_DIR=str(ROOT / "lib/kizu"))
    env.pop("KIZU_TV_BISECT_SOURCE", None)
    if source is not None:
        env["KIZU_TV_BISECT_SOURCE"] = str(Path(source).resolve())
    result = subprocess.run([str(kizu), "test", "--filter", "tv_bisect", "compiler"], cwd=ROOT, env=env,
                            capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"tv-direct bisect: kizu test --filter tv_bisect failed\n{result.stdout}{result.stderr}")
    names = (out / "passes.txt").read_text().splitlines()
    chain = [(name, (out / f"pass-{index}.ir").read_text()) for index, name in enumerate(names)]
    selected = {target.short: (out / f"selected-{target.short}.mir").read_text() for target in TARGETS}
    return chain, selected


class SsaOracle:
    def __init__(self, solver, chain, names, steps):
        self.solver = solver
        self.chain = chain
        self.names = names
        self.steps = steps
        self.checks = 0

    def broken(self, index):
        self.checks += 1
        report = tv.check_module(self.solver, self.chain[0][1], self.chain[index][1], "opt", self.steps, self.names)
        return report.refuted[0] if report.refuted else None


def first_broken(oracle, last):
    witness = oracle.broken(last)
    if witness is None:
        return None
    good, bad = 0, last
    while bad - good > 1:
        middle = (good + bad) // 2
        found = oracle.broken(middle)
        if found is None:
            good = middle
        else:
            bad, witness = middle, found
    return bad, witness


def backend_step(solver, build, source, target, selected, names, steps):
    ssa = build.ssa(source, "opt", target)
    report = check_stage(solver, ssa, MirStage(target, selected), steps, f"{target.name}/selected", names)
    if report.refuted:
        return "Direct MIR instruction selection", report.refuted[0]
    mir = MirStage(target, build.mir(source, "opt", target))
    report = check_stage(solver, ssa, mir, steps, f"{target.name}/mir", names)
    if report.refuted:
        return "register allocation", report.refuted[0]
    obj = ObjStage(target, parse(build.obj(source, "opt", target)), mir)
    report = check_stage(solver, ssa, obj, steps, f"{target.name}/obj", names)
    if report.refuted:
        return "machine code encoding", report.refuted[0]
    return None


def bisect(kizu, source, target, names, steps, timeout, workdir):
    chain, selected = snapshots(kizu, source, workdir)
    z3 = shutil.which("z3")
    ssa_solver = tv.Solver(z3, timeout)
    oracle = SsaOracle(ssa_solver, chain, names, steps)
    found = first_broken(oracle, len(chain) - 1)
    ssa_solver.close()
    if found is not None:
        index, (title, detail) = found
        return f"optimizer pass {chain[index][0]} ({index} of {len(chain) - 2}, {oracle.checks} checks): {title}: {detail}"
    solver = Solver(z3, timeout)
    try:
        step = backend_step(solver, Build(kizu, workdir), source, target, selected[target.short], names, steps)
    finally:
        solver.close()
    if step is None:
        return None
    where, (title, detail) = step
    return f"{where}: {title}: {detail}"


def inject(text, name):
    lines = text.splitlines()
    head = f"fn {name}("
    start = next(i for i, line in enumerate(lines) if line.startswith(head))
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("}"):
            break
        if INJECTED.search(lines[i]):
            lines[i] = INJECTED.sub("binary.- ", lines[i], count=1)
            return "\n".join(lines) + "\n"
    raise SystemExit(f"tv-direct bisect: nothing to inject into {name}")


def inject_selection(text, name):
    lines = text.splitlines()
    head = f"fn {mangle(name)} "
    start = next(i for i, line in enumerate(lines) if line.startswith(head))
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("fn "):
            break
        if lines[i].lstrip().startswith("Add rd="):
            lines[i] = lines[i].replace("Add rd=", "Sub rd=", 1)
            return "\n".join(lines) + "\n"
    raise SystemExit(f"tv-direct bisect: no Add to inject into the selected MIR of {name}")


def selection_fault(solver, chain, selected, steps):
    target = TARGETS[0]
    names = {SAMPLE_FUNCTION}
    clean = check_stage(solver, chain[-1][1], MirStage(target, selected[target.short]), steps, "selected", names)
    broken = MirStage(target, inject_selection(selected[target.short], SAMPLE_FUNCTION))
    faulty = check_stage(solver, chain[-1][1], broken, steps, "selected", names)
    return len(clean.proved) == 1 and len(faulty.refuted) == 1


def self_test(kizu, steps, timeout, workdir):
    chain, selected = snapshots(kizu, None, workdir)
    last = len(chain) - 1
    picks = sorted({1, last // 3, last // 2, last - 1})
    z3 = shutil.which("z3")
    solver = tv.Solver(z3, timeout)
    caught = 0
    for pass_index in picks:
        broken = chain[:pass_index] + [(name, inject(text, SAMPLE_FUNCTION)) for name, text in chain[pass_index:]]
        oracle = SsaOracle(solver, broken, {SAMPLE_FUNCTION}, steps)
        found = first_broken(oracle, last)
        hit = found is not None and found[0] == pass_index
        caught += hit
        named = chain[found[0]][0] if found else "nothing"
        print(f"  {'caught' if hit else 'MISSED':<7} fault injected after {chain[pass_index][0]}: "
              f"bisect names {named} in {oracle.checks} checks")
    capped = solver.capped()
    solver.close()
    backend = Solver(z3, timeout)
    selection = selection_fault(backend, chain, selected, steps)
    capped = capped and backend.capped()
    backend.close()
    caught += selection
    print(f"  {'caught' if selection else 'MISSED':<7} fault injected into instruction selection: "
          f"the selected MIR is refuted and the clean one proved")
    total = len(picks) + 1
    if not capped:
        print(f"tv-direct bisect: z3 runs without the {tv.z3_memory_mb()} MB memory cap")
        caught = -1
    print(f"tv-direct bisect self-test: {max(caught, 0)}/{total} injected faults named")
    return caught == total


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tv-direct bisect", description=DESCRIPTION)
    parser.add_argument("kizu", type=Path)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("--function", action="append")
    parser.add_argument("--triple", default=TARGETS[0].triple, choices=[t.triple for t in TARGETS])
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=5)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    kizu = args.kizu.resolve(strict=True)
    if shutil.which("z3") is None:
        print("tv-direct bisect: z3 is not on PATH", file=sys.stderr)
        return 2
    started = time.monotonic()
    ok = True
    with tempfile.TemporaryDirectory(prefix="tv-bisect-") as workdir:
        if args.self_test:
            ok = self_test(kizu, args.steps, args.timeout, workdir)
        if args.source is not None:
            target = next(t for t in TARGETS if t.triple == args.triple)
            names = set(args.function) if args.function else None
            verdict = bisect(kizu, args.source, target, names, args.steps, args.timeout, workdir)
            print(f"tv-direct bisect: {verdict or 'every step preserves the lowered SSA'}")
            ok = ok and verdict is None
    print(f"tv-direct bisect: {time.monotonic() - started:.1f}s")
    return 0 if ok else 1
