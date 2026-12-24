#!/usr/bin/env python3
"""Verify real Kizu corpus programs across native, wasm32-wasi, and wasm32-browser x (default, --opt, --opt=size)."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import difflib
import os
from pathlib import Path
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent

OPT_LEVELS = (
    ("default", ()),
    ("opt", ("--opt",)),
    ("opt=size", ("--opt=size",)),
)

TARGET_SPECIFIC = {
    Path("examples/else_if.kizu"): "prints the compile-time target",
    Path("examples/target_os.kizu"): "prints the compile-time target OS",
}

NONDETERMINISTIC_OUTPUT = {
    Path("examples/std_time.kizu"),
    Path("examples/std_time_monotonic.kizu"),
    Path("examples/std_time_unix.kizu"),
}


def discover_examples():
    cases = []
    for source in sorted(Path("examples").rglob("*.kizu")):
        if "negative" in source.parts:
            continue
        package = next((p for p in source.parents if (p / "kizu.toml").is_file()), None)
        if package is not None and source != package / "src/main.kizu":
            continue
        block = []
        for line in reversed(source.read_text().splitlines()):
            if line == "//" or line.startswith("// "):
                block.append(line[3:])
            elif block or line.strip():
                break
        lines = list(reversed(block))
        if not lines or not lines[0].strip():
            continue
        directive, *args = lines[0].split()
        if directive != "run":
            continue
        metadata = lines[1:]
        if "output:" in metadata:
            metadata = metadata[:metadata.index("output:")]
        bindings = [line.removeprefix("env: ") for line in metadata if line.startswith("env: ")]
        dirs = [line.removeprefix("dir: ") for line in metadata if line.startswith("dir: ")]
        features = set()
        for line in metadata:
            if line.startswith("features:"):
                features.update(line.split()[1:])
        cases.append((package or source, args[1:], bindings, dirs, features))
    extra = Path("tests/fixtures/wasm/deep_recursion.kizu")
    if extra.is_file():
        cases.append((extra, [], [], [], set()))
    return cases


def run(command, env, timeout=120):
    return subprocess.run(
        command, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout
    )


def wasm_unsupported_reason(target, stderr):
    text = stderr.decode(errors="replace").strip()
    marker = f"wasm error: target {target} does not support "
    if marker in text:
        return text
    if "does not fit usize" in text or "does not fit isize" in text:
        return text
    return None


def exit_status(result):
    if result.returncode == -signal.SIGABRT and result.stderr.startswith(b"runtime error: "):
        return 1
    return result.returncode


def diff_preview(left_name, left_bytes, right_name, right_bytes):
    diff = difflib.diff_bytes(
        difflib.unified_diff,
        left_bytes.splitlines(keepends=True),
        right_bytes.splitlines(keepends=True),
        left_name.encode(),
        right_name.encode(),
    )
    return b"".join(line for _, line in zip(range(20), diff)).decode(errors="replace")


def validate_wasm_batch(wasm_entries, env):
    if not wasm_entries:
        return []
    script = (
        "const fs = require('node:fs');\n"
        "for (const p of process.argv.slice(1)) {\n"
        "  try {\n"
        "    new WebAssembly.Module(fs.readFileSync(p));\n"
        "  } catch (e) {\n"
        "    process.stderr.write(p + '\\t' + String(e && e.message || e) + '\\n');\n"
        "    process.exitCode = 1;\n"
        "  }\n"
        "}\n"
    )
    failures = []
    chunk_size = 100
    for start in range(0, len(wasm_entries), chunk_size):
        chunk = wasm_entries[start:start + chunk_size]
        path_to_meta = {str(path): (source, level) for path, source, level in chunk}
        result = run(["node", "-e", script, *path_to_meta.keys()], env, timeout=120)
        if result.returncode != 0:
            reported = False
            for line in result.stderr.decode(errors="replace").splitlines():
                if "\t" in line:
                    bad_path, msg = line.split("\t", 1)
                    meta = path_to_meta.get(bad_path)
                    if meta is not None:
                        failures.append((meta[0], "wasm32-browser", meta[1], f"WebAssembly.Module validation failed: {msg}"))
                        reported = True
            if not reported:
                failures.append((chunk[0][1], "wasm32-browser", chunk[0][2],
                                 f"node WebAssembly.Module batch validation failed:\n{result.stderr.decode(errors='replace')}"))
    return failures


def check_example(kizu, work, case, env, gpu_expect, targets):
    source, args, bindings, dirs, features = case
    work.mkdir(parents=True, exist_ok=True)
    build_env = env | {"TMPDIR": str(work)}
    native_env = build_env | dict(binding.split("=", 1) for binding in bindings)
    skip_exec = ("std-gpu" in features and gpu_expect == "none")
    nondet = source in NONDETERMINISTIC_OUTPUT

    stats = {
        "native_ok": 0,
        "wasi_ok": 0,
        "wasi_skip": 0,
        "browser_ok": 0,
        "browser_skip": 0,
    }
    browser_wasms = []
    failures = []

    native_base = None
    if "native" in targets:
        for level_name, flags in OPT_LEVELS:
            exe = work / f"native-{level_name}"
            cmd = [str(kizu), "build", "--target", "native", *flags, "-o", str(exe), str(source)]
            try:
                built = run(cmd, build_env)
            except subprocess.TimeoutExpired:
                failures.append((source, "native", level_name, f"build timed out: {' '.join(cmd)}"))
                break
            if built.returncode != 0:
                failures.append((source, "native", level_name,
                                 f"build failed:\n{built.stderr.decode(errors='replace')}"))
                break
            if not skip_exec:
                try:
                    res = run([str(exe), *args], native_env)
                except subprocess.TimeoutExpired:
                    failures.append((source, "native", level_name, "execution timed out"))
                    break
                code = exit_status(res)
                if code != 0:
                    failures.append((source, "native", level_name,
                                     f"exited {code}\nstderr: {res.stderr.decode(errors='replace')}"))
                    break
                if native_base is None:
                    native_base = (code, res.stdout, res.stderr)
                elif not nondet:
                    if (code, res.stdout, res.stderr) != native_base:
                        detail = diff_preview("native-default", native_base[1], f"native-{level_name}", res.stdout)
                        failures.append((source, "native", level_name,
                                         f"output differs from native default\n{detail}"))
                        break
            stats["native_ok"] += 1

    if "wasm32-wasi" in targets:
        wasi_command = ["wasmtime", "run", "-C", "parallel-compilation=n"]
        for binding in bindings:
            wasi_command.extend(["--env", binding])
        for directory in dirs:
            wasi_command.extend(["--dir", directory])

        wasi_base = None
        for level_name, flags in OPT_LEVELS:
            wasm_path = work / f"wasi-{level_name}.wasm"
            cmd = [str(kizu), "build", "--target", "wasm32-wasi", "--emit", "wasm", *flags, "-o", str(wasm_path), str(source)]
            try:
                built = run(cmd, build_env)
            except subprocess.TimeoutExpired:
                failures.append((source, "wasm32-wasi", level_name, f"build timed out: {' '.join(cmd)}"))
                break
            if built.returncode != 0:
                if level_name == "default" and wasm_unsupported_reason("wasm32-wasi", built.stderr) is not None:
                    stats["wasi_skip"] += 1
                    break
                failures.append((source, "wasm32-wasi", level_name,
                                 f"build failed:\n{built.stderr.decode(errors='replace')}"))
                break
            try:
                res = run([*wasi_command, str(wasm_path), *args], build_env)
            except subprocess.TimeoutExpired:
                failures.append((source, "wasm32-wasi", level_name, "wasmtime execution timed out"))
                break
            if res.returncode != 0:
                failures.append((source, "wasm32-wasi", level_name,
                                 f"wasmtime exited {res.returncode}\nstderr: {res.stderr.decode(errors='replace')}"))
                break
            if wasi_base is None:
                wasi_base = (res.returncode, res.stdout, res.stderr)
                if native_base is not None and source not in TARGET_SPECIFIC and not nondet:
                    if wasi_base != native_base:
                        detail = diff_preview("native-default", native_base[1], "wasi-default", wasi_base[1])
                        failures.append((source, "wasm32-wasi", level_name,
                                         f"differs from native default\n{detail}"))
                        break
            elif not nondet and (res.returncode, res.stdout, res.stderr) != wasi_base:
                detail = diff_preview("wasi-default", wasi_base[1], f"wasi-{level_name}", res.stdout)
                failures.append((source, "wasm32-wasi", level_name,
                                 f"differs from wasi default\n{detail}"))
                break
            stats["wasi_ok"] += 1

    if "wasm32-browser" in targets:
        for level_name, flags in OPT_LEVELS:
            wasm_path = work / f"browser-{level_name}.wasm"
            cmd = [str(kizu), "build", "--target", "wasm32-browser", "--emit", "wasm", *flags, "-o", str(wasm_path), str(source)]
            try:
                built = run(cmd, build_env)
            except subprocess.TimeoutExpired:
                failures.append((source, "wasm32-browser", level_name, f"build timed out: {' '.join(cmd)}"))
                break
            if built.returncode != 0:
                if level_name == "default" and wasm_unsupported_reason("wasm32-browser", built.stderr) is not None:
                    stats["browser_skip"] += 1
                    break
                failures.append((source, "wasm32-browser", level_name,
                                 f"build failed:\n{built.stderr.decode(errors='replace')}"))
                break
            browser_wasms.append((wasm_path, source, level_name))
            stats["browser_ok"] += 1

    return stats, browser_wasms, failures


def check_behavior_suite(kizu, env):
    failures = []
    for level_name, flags in OPT_LEVELS:
        cmd = [str(kizu), "test", *flags, "tests/behavior"]
        res = run(cmd, env, timeout=300)
        if res.returncode != 0:
            detail = (res.stdout + res.stderr).decode(errors="replace")
            failures.append((Path("tests/behavior"), "native-test", level_name, detail))
        else:
            print(f"opt-matrix: tests/behavior ({level_name}) ok")
    return failures


def check_compiler_browser(kizu, env):
    failures = []
    for level_name, flags in (("opt", ("--opt",)), ("opt=size", ("--opt=size",))):
        cmd = ["node", str(ROOT / "scripts/check-wasm-compiler.mjs"), str(kizu), *flags]
        res = run(cmd, env, timeout=300)
        if res.returncode != 0:
            detail = (res.stdout + res.stderr).decode(errors="replace")
            failures.append((Path("compiler"), "wasm32-browser", level_name, detail))
        else:
            for line in res.stdout.decode(errors="replace").splitlines():
                if "bytes, gzip" in line:
                    print(f"opt-matrix: {line}")
    return failures


def print_failure(kizu_arg, source, target, level_name, detail):
    flag = "" if level_name == "default" else f" --{level_name}"
    print(f"FAIL {source} [{target} {level_name}]:", file=sys.stderr)
    print(detail.rstrip(), file=sys.stderr)
    print("Reproduce:", file=sys.stderr)
    if target == "native-test":
        print(f"  {kizu_arg} test{flag} {source}", file=sys.stderr)
    elif target == "wasm32-browser" and str(source) == "compiler":
        print(f"  node scripts/check-wasm-compiler.mjs {kizu_arg}{flag}", file=sys.stderr)
    elif target.startswith("wasm32-"):
        print(f"  {kizu_arg} build --target {target} --emit wasm{flag} -o /tmp/repro.wasm {source}", file=sys.stderr)
    else:
        print(f"  {kizu_arg} build --target native{flag} -o /tmp/repro {source}", file=sys.stderr)
    if str(source) not in ("compiler", "tests/behavior"):
        print(f"Bisect hint:\n  scripts/tv-direct.sh bisect {kizu_arg} {source}", file=sys.stderr)
    print("", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kizu", type=Path)
    parser.add_argument("--jobs", default=1, type=int)
    parser.add_argument("--max-examples", default=0, type=int)
    parser.add_argument("--only-feature", default=None, type=str)
    parser.add_argument("--targets", default="native,wasm32-wasi,wasm32-browser", type=str)
    parser.add_argument("--skip-behavior", action="store_true")
    parser.add_argument("--skip-compiler-browser", action="store_true")
    args = parser.parse_args()

    valid_targets = {"native", "wasm32-wasi", "wasm32-browser"}
    targets = {item.strip() for item in args.targets.split(",") if item.strip()}
    if not targets or not targets.issubset(valid_targets):
        parser.error(f"--targets must be a comma-separated subset of {sorted(valid_targets)}")

    if args.jobs < 1:
        parser.error("--jobs must be positive")
    required_tools = []
    if "wasm32-wasi" in targets:
        required_tools.append("wasmtime")
    if "wasm32-browser" in targets or not args.skip_compiler_browser:
        required_tools.append("node")
    for tool in required_tools:
        if not shutil.which(tool):
            parser.error(f"{tool} is required")

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    kizu = args.kizu.resolve(strict=True)
    os.chdir(ROOT)

    cases = discover_examples()
    if args.only_feature:
        cases = [case for case in cases if args.only_feature in case[4]]
    if args.max_examples > 0:
        cases = cases[:args.max_examples]
    if not cases:
        if args.only_feature:
            parser.error(f"no runnable example cases discovered for feature {args.only_feature!r}")
        parser.error("no runnable example cases discovered")

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="kizu-opt-matrix-") as scratch:
        work = Path(scratch)
        env = os.environ | {
            "KIZU": str(kizu),
            "KIZU_LIB_DIR": str(ROOT / "lib/kizu"),
        }
        env.setdefault("KIZU_CACHE_DIR", str(work / "cache"))
        gpu_expect = env.get("KIZU_GPU_EXPECT", "")

        totals = {
            "native_ok": 0,
            "wasi_ok": 0,
            "wasi_skip": 0,
            "browser_ok": 0,
            "browser_skip": 0,
        }
        all_browser_wasms = []
        all_failures = []

        def worker(job):
            index, case = job
            return check_example(kizu, work / f"case-{index}", case, env, gpu_expect, targets)

        if args.jobs == 1:
            results = [worker(job) for job in enumerate(cases)]
        else:
            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                results = list(pool.map(worker, enumerate(cases)))

        for stats, browser_wasms, failures in results:
            for key in totals:
                totals[key] += stats[key]
            all_browser_wasms.extend(browser_wasms)
            all_failures.extend(failures)

        browser_validation_failures = validate_wasm_batch(all_browser_wasms, env)
        all_failures.extend(browser_validation_failures)

        if not args.skip_behavior:
            all_failures.extend(check_behavior_suite(kizu, env))

        if not args.skip_compiler_browser:
            all_failures.extend(check_compiler_browser(kizu, env))

        elapsed = time.monotonic() - started
        if all_failures:
            for source, target, level_name, detail in all_failures:
                print_failure(args.kizu, source, target, level_name, detail)
            print(
                f"opt-matrix: FAILED ({len(all_failures)} failure(s)) across {len(cases)} examples in {elapsed:.1f}s",
                file=sys.stderr,
            )
            return 1

        print(
            f"opt-matrix: {len(cases)} examples ok in {elapsed:.1f}s "
            f"(native={totals['native_ok']}, wasi={totals['wasi_ok']} [skip={totals['wasi_skip']}], "
            f"browser={totals['browser_ok']} validated [skip={totals['browser_skip']}])"
        )
        return 0


if __name__ == "__main__":
    sys.exit(main())
