#!/usr/bin/env python3
"""Compare native direct builds with wasm32-wasi under Wasmtime."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import difflib
import os
import re
import resource
import signal
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
WASI_UNSUPPORTED = {
    b"evented std::io",
    b"export `c`",
    b"extern `c`",
    b"std::coro",
    b"std::fs::File",
    b"std::fs::ReadDir",
    b"std::fs::FileMetadata",
    b"std::fs::MappedFile",
    b"std::net",
    b"std::process::run",
    b"std::thread",
    b"std::time::monotonic_millis",
    b"std::time::unix_millis",
}
TARGET_SPECIFIC = {
    Path("examples/else_if.kizu"): "prints the compile-time target",
    Path("examples/target_os.kizu"): "prints the compile-time target OS",
}


def example_cases():
    for source in sorted(Path("examples").rglob("*.kizu")):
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
        if directive not in ("run", "run-fails"):
            continue
        metadata = lines[1:]
        if "output:" in metadata:
            metadata = metadata[:metadata.index("output:")]
        bindings = [line.removeprefix("env: ") for line in metadata if line.startswith("env: ")]
        dirs = [line.removeprefix("dir: ") for line in metadata if line.startswith("dir: ")]
        features = [line for line in metadata if line.startswith("features:")]
        wasm_opt = any("wasm-opt" in line.split()[1:] for line in features)
        yield package or source, args[1:], bindings, dirs, directive == "run-fails", wasm_opt


def run(command, env, timeout=60):
    return subprocess.run(
        command, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout
    )


def unsupported_reason(stderr):
    prefix = b"error: wasm error: "
    diagnostic = stderr.strip().removeprefix(prefix)
    capability = diagnostic.removeprefix(b"target wasm32-wasi does not support ")
    if capability in WASI_UNSUPPORTED:
        return diagnostic.decode()
    return None


def native_command(executable, args, must_fail):
    # glibc abort discards buffered stdout, while WASI writes before proc_exit.
    if must_fail and sys.platform == "linux":
        return ["stdbuf", "-o0", executable, *args]
    return [executable, *args]


def exit_status(result):
    # Native runtime panics call abort. WASI panics use proc_exit(1).
    if result.returncode == -signal.SIGABRT and result.stderr.startswith(b"runtime error: "):
        return 1
    return result.returncode


def check_case(kizu, work, case, env, generated_cases=None, *, binary=False, opt=False, compare_wat=False):
    source, args, bindings, dirs, must_fail, wasm_opt = case
    if source in TARGET_SPECIFIC:
        return "SKIP", TARGET_SPECIFIC[source]
    wasm = work / ("program.wasm" if binary else "program.wat")
    native = work / "program"
    work.mkdir()
    build_env = env | {"TMPDIR": str(work)}
    try:
        command = [kizu, "build", "--target", "wasm32-wasi"]
        if binary:
            command.extend(["--emit", "wasm", "-o", wasm])
        if opt:
            command.append("--opt")
        result = run([*command, source], build_env)
        if result.returncode:
            if generated_cases is None and (reason := unsupported_reason(result.stderr)):
                return "SKIP", reason
            return "FAIL", f"WASI build failed\n{result.stderr.decode(errors='replace')}"
        if not binary:
            wasm.write_bytes(result.stdout)

        wasi_command = ["wasmtime", "run", "-C", "parallel-compilation=n"]
        for binding in bindings:
            wasi_command.extend(["--env", binding])
        for directory in dirs:
            wasi_command.extend(["--dir", directory])
        wasi = run([*wasi_command, wasm, *args], build_env)
        if generated_cases is not None and len(wasi.stdout.splitlines()) != 2 * generated_cases:
            return "FAIL", f"WASI did not report {generated_cases} cases (exit {wasi.returncode})\n{wasi.stderr!r}"
        if compare_wat:
            wat = work / "roundtrip.wat"
            wat_command = [kizu, "build", "--target", "wasm32-wasi", "--emit", "wat"]
            if opt:
                wat_command.append("--opt")
            built = run([*wat_command, source], build_env)
            if built.returncode:
                return "FAIL", f"WAT build failed\n{built.stderr.decode(errors='replace')}"
            wat.write_bytes(built.stdout)
            text = run([*wasi_command, wat, *args], build_env)
            if (text.returncode, text.stdout, text.stderr) != (wasi.returncode, wasi.stdout, wasi.stderr):
                return "FAIL", "binary and WAT execution differ"
        for level in ("--opt", "--opt=size") if wasm_opt and not opt else ():
            result = run([*command, level, source], build_env)
            if result.returncode:
                return "FAIL", f"WASI {level} build failed\n{result.stderr.decode(errors='replace')}"
            if not binary:
                wasm.write_bytes(result.stdout)
            optimized = run([*wasi_command, wasm, *args], build_env)
            if (optimized.returncode, optimized.stdout, optimized.stderr) != (
                wasi.returncode, wasi.stdout, wasi.stderr
            ):
                return "FAIL", (f"WASI {level} result differs (default {wasi.returncode}, {level} {optimized.returncode})"
                                f"\ndefault stdout: {wasi.stdout!r}\n{level} stdout: {optimized.stdout!r}"
                                f"\ndefault stderr: {wasi.stderr!r}\n{level} stderr: {optimized.stderr!r}")
        native_env = build_env | dict(binding.split("=", 1) for binding in bindings)
        variants = [("unoptimized", []), ("opt", ["--opt"]), ("debug info", ["-g"])]
        if generated_cases is not None:
            variants.append(("opt=size", ["--opt=size"]))
        for variant, flags in variants:
            build = run(
                [kizu, "build", "--target", "native", *flags,
                 "-o", native, source],
                build_env,
            )
            if build.returncode:
                return "FAIL", f"direct {variant} build failed\n{build.stderr.decode(errors='replace')}"
            direct = run(native_command(native, args, must_fail), native_env)
            if exit_status(direct) != wasi.returncode:
                return "FAIL", (f"direct {variant} exited {direct.returncode}, WASI exited {wasi.returncode}"
                        f"\ndirect stderr: {direct.stderr!r}\nWASI stderr: {wasi.stderr!r}")
            for stream in ("stdout", "stderr"):
                expected = getattr(wasi, stream)
                actual = getattr(direct, stream)
                if expected != actual and stream == "stderr" and "-g" in flags and must_fail:
                    actual = re.sub(
                        rb"^(runtime error: [^\n]+) at [1-9][0-9]*:[1-9][0-9]*(?=\n)",
                        rb"\1", actual, count=1,
                    )
                if expected != actual:
                    diff = difflib.diff_bytes(
                        difflib.unified_diff,
                        expected.splitlines(keepends=True), actual.splitlines(keepends=True),
                        b"WASI", b"direct",
                    )
                    lines = b"".join(line for _, line in zip(range(20), diff))
                    detail = lines.decode(errors="replace")
                    if generated_cases is not None and stream == "stdout":
                        detail += first_generated_difference(source, expected, actual)
                    return "FAIL", f"direct {variant} {stream} differs\n{detail}"
        if (wasi.returncode != 0) != must_fail:
            return "FAIL", f"unexpected exit {wasi.returncode}\nWASI stderr: {wasi.stderr!r}"
    except subprocess.TimeoutExpired as error:
        return "FAIL", f"timed out: {error.cmd}"
    return "MATCH", ""


def first_generated_difference(source, expected, actual):
    for index, (wasi_line, native_line) in enumerate(zip(expected.splitlines(), actual.splitlines())):
        if wasi_line != native_line:
            case_id = index // 2
            program = (source / "src/main.kizu").read_text()
            _, _, remaining = program.partition(f"// case {case_id}\n")
            body, _, _ = remaining.partition(f"// end {case_id}\n")
            return f"first difference: generated case {case_id}\n{body}"
    return ""


def verify_wasi_stdio(kizu, work, env):
    source = ROOT / "compiler/tests/fixtures/stdio.kizu"
    wasm = work / "stdio.wasm"
    build = run([kizu, "build", "--target", "wasm32-wasi", "--emit", "wasm", "-o", wasm, source], env)
    if build.returncode:
        print(build.stderr.decode(errors="replace"), file=sys.stderr)
        return False
    check = run(
        [sys.executable, ROOT / "compiler/tests/check_stdio.py",
         "wasmtime", "run", "-C", "parallel-compilation=n", wasm],
        env,
    )
    if check.returncode:
        print(check.stderr.decode(errors="replace"), file=sys.stderr)
        return False
    print("WASI stdio: ok")
    return True


def verify_wasm_runtime(kizu, work, env):
    fixtures = ROOT / "compiler/tests/fixtures"
    compute = work / "compute.kizu"
    compute.write_text("fn main() -> void {}\n")
    sources = (compute, ROOT / "examples/hello.kizu",
               fixtures / "wasm_alloc_churn.kizu", fixtures / "stdio_write_errors.kizu",
               fixtures / "wasm_preopens.kizu")
    binaries = []
    for source in sources:
        wasm = work / (source.stem + ".wasm")
        built = run([kizu, "build", "--target", "wasm32-wasi", "--emit", "wasm", "-o", wasm, source], env)
        if built.returncode:
            print(built.stderr.decode(errors="replace"), file=sys.stderr)
            return False
        binaries.append(wasm)

    root, outer, inner = (work / name for name in ("root", "outer", "inner"))
    (root / "assets2").mkdir(parents=True)
    (root / "assets/nested").mkdir(parents=True)
    outer.mkdir()
    inner.mkdir()
    (root / "assets2/file").write_text("root")
    (root / "assets/nested/file").write_text("shadowed")
    (outer / "file").write_text("outer")
    (outer / "rename-me").write_text("rename")
    (inner / "file").write_text("inner")
    preopens = run(["wasmtime", "run", "--dir", f"{root}::/",
                    "--dir", f"{outer}::/assets", "--dir", f"{inner}::/assets/nested",
                    "--dir", f"{inner}::relative", binaries[-1]], env)
    if preopens.returncode:
        print(preopens.stderr.decode(errors="replace"), file=sys.stderr)
        return False
    runtime = run(["node", ROOT / "compiler/tests/check_wasm_runtime.mjs", *binaries[:-1]], env)
    if runtime.returncode:
        print(runtime.stderr.decode(errors="replace"), file=sys.stderr)
        return False
    print("WASI runtime: memory and imports, short writes, allocation reuse, and preopens")
    return True


def verify_integer_traps(kizu, work, env):
    source = work / "integer-traps.kizu"
    cases = [
        (kind, op, divisor)
        for kind in ("i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64")
        for op in ("/", "%")
        for divisor in ("0", "zero")
    ]
    arms = [
        f"{index} => {{ let _ = cast<{kind}>(17) {op} cast<{kind}>({divisor}); }},"
        for index, (kind, op, divisor) in enumerate(cases)
    ]
    source.write_text(
        "import std::process;\n"
        "fn main() {\n"
        "    let mode = process::arg_count();\n"
        "    let zero = process::arg_count() - mode;\n"
        "    match mode {\n        " + "\n        ".join(arms) + "\n        _ => {},\n    }\n}\n"
    )
    for variant, flags in (("default", []), ("opt", ["--opt"]), ("debug", ["-g"])):
        native = work / f"integer-traps-{variant}"
        built = run([kizu, "build", "--target", "native", *flags, "-o", native, source], env)
        if built.returncode:
            print(built.stderr.decode(errors="replace"), file=sys.stderr)
            return False
        for index, case in enumerate(cases):
            result = run([native, *(["x"] * index)], env)
            if result.returncode not in (-signal.SIGFPE, -signal.SIGTRAP, -signal.SIGILL):
                print(f"Native {variant} {case} did not trap: {result.returncode} {result.stderr!r}", file=sys.stderr)
                return False
    for variant, flags in (("default", []), ("opt", ["--opt"])):
        wasm = work / f"integer-traps-{variant}.wasm"
        built = run([kizu, "build", "--target", "wasm32-wasi", "--emit", "wasm", *flags, "-o", wasm, source], env)
        if built.returncode:
            print(built.stderr.decode(errors="replace"), file=sys.stderr)
            return False
        for index, case in enumerate(cases):
            result = run(["wasmtime", "run", "-C", "parallel-compilation=n", wasm, *(["x"] * index)], env)
            if result.returncode == 0 or b"integer divide by zero" not in result.stderr:
                print(f"WASI {variant} {case} did not trap: {result.returncode} {result.stderr!r}", file=sys.stderr)
                return False
    print("Integer zero-divisor traps: 32 cases each in native default, --opt, -g and WASI default, --opt")
    return True


def verify_pointer_ranges(kizu, work, env):
    cases = {
        "literal-usize": ("fn main() { let n: usize = 5000000000; print(n); }", b"does not fit usize"),
        "literal-isize": ("fn main() { let n: isize = -2147483649; print(n); }", b"does not fit isize"),
        "comptime-usize": ("fn main() { let n: usize = comptime (4294967295 + 1); print(n); }", b"does not fit usize"),
        "comptime-isize": ("fn main() { let n: isize = comptime (2147483647 + 1); print(n); }", b"does not fit isize"),
        "match-usize": ("fn f(x: usize) { match x { 4294967296 => {}, _ => {} } } fn main() {}", b"does not fit usize"),
        "match-isize": ("fn f(x: isize) { match x { -2147483649 => {}, _ => {} } } fn main() {}", b"does not fit isize"),
        "interval-usize": ("type Wide = usize where 1..=4294967296; fn main() {}", b"bound does not fit"),
        "interval-isize": ("type Wide = isize where -2147483649..=1; fn main() {}", b"bound does not fit"),
        "const-usize": (
            "const N = comptime (4294967295 + 1); fn main() { let n: usize = N; print(n); }",
            b"does not fit usize",
        ),
        "const-isize": (
            "const N = comptime (-2147483648 - 1); fn main() { let n: isize = N; print(n); }",
            b"does not fit isize",
        ),
    }
    for name, (program, diagnostic) in cases.items():
        source = work / f"pointer-{name}.kizu"
        source.write_text(program + "\n")
        native = run([kizu, "check", source], env)
        if native.returncode:
            print(f"Native check rejected {name}: {native.stderr!r}", file=sys.stderr)
            return False
        for target in ("wasm32-wasi", "wasm32-browser"):
            result = run([kizu, "build", "--target", target, source], env)
            if result.returncode == 0 or diagnostic not in result.stderr:
                print(f"{target} {name} did not report a range error: {result.stderr!r}", file=sys.stderr)
                return False
    boundaries = work / "pointer-boundaries.kizu"
    boundaries.write_text(
        "fn main() {\n"
        "    let maximum: usize = 0xFFFFFFFF;\n"
        "    let minimum: isize = comptime (-2147483648);\n"
        "    let signed_maximum: isize = 2147483647;\n"
        "    if maximum != 4294967295 or minimum != -2147483648 or signed_maximum != 2147483647 {\n"
        "        let _ = 1 / 0;\n"
        "    }\n"
        "}\n"
    )
    for target in ("wasm32-wasi", "wasm32-browser"):
        binary = work / f"pointer-boundaries-{target}.wasm"
        result = run([kizu, "build", "--target", target, "--emit", "wasm", "-o", binary, boundaries], env)
        if result.returncode:
            print(f"{target} rejected valid pointer boundaries: {result.stderr!r}", file=sys.stderr)
            return False
        if target == "wasm32-wasi":
            result = run(["wasmtime", "run", binary], env)
            if result.returncode:
                print(f"{target} pointer boundaries failed: {result.stderr!r}", file=sys.stderr)
                return False
    print("Pointer ranges: 10 sources accepted by native check and rejected by both Wasm targets")
    return True


def verify_udp_capability(kizu, work, env):
    source = work / "udp_bind.kizu"
    source.write_text(
        'import std::io;\n'
        'import std::net;\n'
        'fn main() -> net::Error!void {\n'
        '    let handle = io::blocking();\n'
        '    let socket = try net::udp_bind(handle, "127.0.0.1:0");\n'
        '    try socket.close(handle);\n'
        '    return;\n'
        '}\n'
    )
    for target in ("wasm32-wasi", "wasm32-browser"):
        result = run([kizu, "build", "--target", target, "-o", work / "udp.wasm", source], env)
        diagnostic = f"target {target} does not support std::net".encode()
        if result.returncode == 0 or diagnostic not in result.stderr:
            print(f"{target} did not reject UDP sockets: {result.stderr!r}", file=sys.stderr)
            return False
    print("UDP sockets: both Wasm targets reject the std::net capability")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kizu", type=Path)
    parser.add_argument("--generated", action="store_true")
    parser.add_argument("--seed", default=1, type=int)
    parser.add_argument("--cases", default=4000, type=int)
    parser.add_argument("--jobs", default=min(os.cpu_count() or 1, 4), type=int)
    args = parser.parse_args()
    if args.jobs < 1 or args.cases < 1:
        parser.error("--jobs and --cases must be positive")
    if not shutil.which("wasmtime"):
        parser.error("wasmtime is required; run inside nix develop")

    if not args.generated and not shutil.which("node"):
        parser.error("node is required for the mocked WASI runtime test")

    if not args.generated and sys.platform == "linux" and not shutil.which("stdbuf"):
        parser.error("stdbuf is required for comparing Linux panic output")

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    kizu = args.kizu.resolve(strict=True)
    os.chdir(ROOT)
    with tempfile.TemporaryDirectory(prefix="kizu-difftest-wasm-") as scratch:
        work = Path(scratch)
        env = os.environ | {"KIZU_LIB_DIR": str(ROOT / "lib/kizu")}
        env.setdefault("KIZU_CACHE_DIR", str(work / "cache"))
        if args.generated:
            program = work / "generated"
            (program / "src/data").mkdir(parents=True)
            subprocess.run(
                [kizu, "run", "scripts/difftest-gen/main.kizu", "--",
                 str(args.seed), str(args.cases), program],
                env=env, check=True, timeout=60,
            )
            result, detail = check_case(
                kizu, work / "run", (program, [], [], [], False, True), env, args.cases, binary=True, compare_wat=True
            )
            label = f"generated seed {args.seed}, {args.cases} cases"
            if result != "MATCH":
                print(f"{result} {label}: {detail}", file=sys.stderr)
                print(
                    f"Bisect hint:\n"
                    f"  mkdir -p /tmp/kizu-repro/src/data\n"
                    f"  {args.kizu} run scripts/difftest-gen/main.kizu -- {args.seed} {args.cases} /tmp/kizu-repro\n"
                    f"  scripts/tv-direct.sh bisect {args.kizu} /tmp/kizu-repro/src/main.kizu",
                    file=sys.stderr,
                )
                return 1
            print(f"WASI difftest: {label} match (WASI default, --opt, and --opt=size; native default, --opt, --opt=size, and -g)")
            return 0

        for verify in (verify_wasi_stdio, verify_wasm_runtime, verify_integer_traps, verify_pointer_ranges, verify_udp_capability):
            if not verify(kizu, work, env):
                return 1

        binary_sources = (
            Path("compiler/tests/fixtures/wasm_numeric_loops.kizu"),
            Path("compiler/tests/fixtures/wasm_codegen_w2b.kizu"),
            Path("compiler/tests/fixtures/wasm_simd128_w3a.kizu"),
            Path("compiler/tests/fixtures/byte_simd_abi.kizu"),
            Path("compiler/tests/fixtures/wasm_codegen_w3b.kizu"),
            Path("examples/nullable_pointer_memory.kizu"),
            Path("examples/std_crypto_sha3.kizu"),
            Path("lib/kizu/std/src/crypto/quic_test.kizu"),
            Path("examples/std_simd_lanes.kizu"),
            Path("examples/std_simd_bytes.kizu"),
            Path("examples/std_simd_bytes256.kizu"),
            Path("examples/std_simd_float256_quant.kizu"),
            Path("examples/std_simd_float512.kizu"),
            Path("examples/std_simd_int512_vnni.kizu"),
            Path("examples/std_sync_atomics.kizu"),
        )
        for source in binary_sources:
            case = (source, [], [], [], False, False)
            for variant, opt in (("default", False), ("opt", True)):
                result, detail = check_case(
                    kizu, work / f"binary-{source.stem}-{variant}", case, env, binary=True, opt=opt, compare_wat=True
                )
                if result != "MATCH":
                    print(f"{result} WASI binary {source} ({variant}): {detail}", file=sys.stderr)
                    return 1
        oob_source = Path("compiler/tests/fixtures/wasm_simd128_oob_w3a.kizu")
        oob_case = (oob_source, [], [], [], True, False)
        for variant, opt in (("default", False), ("opt", True)):
            result, detail = check_case(
                kizu, work / f"binary-{oob_source.stem}-{variant}", oob_case, env, binary=True, opt=opt
            )
            if result != "MATCH":
                print(f"{result} WASI binary {oob_source} ({variant}): {detail}", file=sys.stderr)
                return 1
        print("WASI binary: numeric, loop, nullable pointer, crypto, SIMD, and atomics regressions match (default and --opt)")

        cases = list(example_cases())
        if not cases:
            parser.error("no runnable example cases discovered")

        def check(job):
            index, case = job
            return check_case(kizu, work / str(index), case, env, binary=True)

        counts = {"MATCH": 0, "SKIP": 0, "FAIL": 0}
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for case, (result, detail) in zip(cases, pool.map(check, enumerate(cases))):
                counts[result] += 1
                if detail:
                    print(f"{result} {case[0]}: {detail}", file=sys.stderr)
                    if result == "FAIL":
                        print(f"Bisect hint: scripts/tv-direct.sh bisect {args.kizu} {case[0]}", file=sys.stderr)
        print(f"WASI difftest: {counts['MATCH']} example cases match "
              f"(native default, --opt, and -g), {counts['SKIP']} skipped, {counts['FAIL']} failed")
        return int(counts["FAIL"] != 0 or counts["MATCH"] == 0)


if __name__ == "__main__":
    sys.exit(main())
