import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


TRACE_RE = re.compile(r"^cached=(\d+)\s+ran=(\d+)\s+impure=(\d+)$")


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def parse_trace(trace_text: str) -> tuple:
    m = TRACE_RE.match(trace_text.strip())
    assert m is not None, f"unexpected trace format: {trace_text!r}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def run_test(
    kizu: str,
    lib_dir: str,
    cache_dir: Path,
    target: str,
    extra_args: list | None = None,
    extra_env: dict | None = None,
    timeout_s: int = 180,
):
    trace_fd, trace_path = tempfile.mkstemp(prefix="kizu-test-trace-")
    os.close(trace_fd)
    try:
        env = {
            **os.environ,
            "KIZU_LIB_DIR": lib_dir,
            "KIZU_CACHE_DIR": str(cache_dir),
            "KIZU_TEST_TRACE_FILE": trace_path,
        }
        if extra_env:
            env.update(extra_env)
        cmd = [kizu, "test"]
        if extra_args:
            cmd.extend(extra_args)
        cmd.append(target)
        t0 = time.monotonic()
        res = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        trace_raw = Path(trace_path).read_text(encoding="utf-8").strip() if Path(trace_path).exists() else ""
        return res, trace_raw, elapsed_ms
    finally:
        Path(trace_path).unlink(missing_ok=True)


def list_test_cache_files(cache_dir: Path) -> list:
    test_dir = cache_dir / "test-v1"
    if not test_dir.exists():
        return []
    return sorted(p for p in test_dir.iterdir() if p.is_file() and p.name.startswith("test-cache-") and p.name.endswith(".v1"))


def test_pure_core_cases(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "pure_pkg"
    cache = tmp / "pure_cache"
    cache.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "pure_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(pkg / "data.txt", "expected-payload")
    write_file(
        pkg / "src/math_mod/math_mod.kizu",
        "pub fn add_bonus(x: i64) -> i64 {\n"
        "    return x + 10;\n"
        "}\n\n"
        "pub fn double_val(x: i64) -> i64 {\n"
        "    return x * 2;\n"
        "}\n",
    )
    write_file(
        pkg / "src/math_mod/math_mod_test.kizu",
        "import std::testing;\n\n"
        'test "t_math_a" {\n'
        "    testing::expect(add_bonus(5) >= 15);\n"
        "}\n\n"
        'test "t_math_b" {\n'
        "    testing::expect_equal<i64>(14, double_val(7));\n"
        "}\n",
    )
    write_file(
        pkg / "src/str_mod/str_mod.kizu",
        "import std::crypto;\n"
        "import std::mem;\n"
        "import std::string;\n\n"
        "pub fn make_greeting(var r: mem::Region, who: []u8) -> string::String {\n"
        '    var s = string::from_bytes(var r, "hi ");\n'
        "    s.append_bytes(var r, who);\n"
        "    return move s;\n"
        "}\n\n"
        "pub fn hash_first_byte(bytes: []u8) -> u8 {\n"
        "    var out = [32]u8{};\n"
        "    let view = out.as_mut_bytes();\n"
        "    crypto::blake3(bytes, var view);\n"
        "    return view[0];\n"
        "}\n",
    )
    write_file(
        pkg / "src/str_mod/str_mod_test.kizu",
        "import std::mem;\n"
        "import std::testing;\n\n"
        'test "t_str_greet" {\n'
        "    region r(mem::page_backing()) {\n"
        '        let g = make_greeting(var r, "kizu");\n'
        '        testing::expect_equal<[]u8>("hi kizu", g.as_bytes());\n'
        "    }\n"
        "}\n\n"
        'test "t_crypto_blake3" {\n'
        '    testing::expect(hash_first_byte("abc") != 0);\n'
        "}\n",
    )
    write_file(
        pkg / "src/embed_mod/embed_mod_test.kizu",
        "import std::testing;\n\n"
        'test "t_embed" {\n'
        '    let raw = @embed_file("data.txt");\n'
        '    testing::expect_equal<[]u8>("expected-payload", raw);\n'
        "}\n",
    )

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"cold failed:\n{res.stderr}"
    assert "test: ok" in res.stdout
    c_cached, c_ran, c_impure = parse_trace(trace_raw)
    assert c_cached == 0 and c_impure == 0 and c_ran >= 5, f"cold trace mismatch: {trace_raw}"
    total = c_ran
    cfiles = list_test_cache_files(cache)
    assert len(cfiles) == 1, f"expected 1 test cache file, got {cfiles}"
    assert cfiles[0].read_bytes()[:8] == b"KZTCK001"
    print(f"case 1a (cold, total={total}): ok", flush=True)

    time.sleep(0.05)
    res, trace_raw, noop_ms = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"noop failed:\n{res.stderr}"
    assert "test: ok" in res.stdout
    assert parse_trace(trace_raw) == (total, 0, 0), f"noop trace mismatch: {trace_raw}"
    print(f"case 1b (noop): ok ({noop_ms:.1f} ms)", flush=True)

    time.sleep(0.05)
    write_file(
        pkg / "src/math_mod/math_mod.kizu",
        "pub fn add_bonus(x: i64) -> i64 {\n"
        "    return x + 20;\n"
        "}\n\n"
        "pub fn double_val(x: i64) -> i64 {\n"
        "    return x * 2;\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"body edit failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (total - 1, 1, 0), f"body edit should re-run only 1 test, got: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (total, 0, 0), f"post-edit noop mismatch: {trace_raw}"
    print("case 2 (body edit selective rerun): ok", flush=True)

    time.sleep(0.05)
    write_file(
        pkg / "src/math_mod/math_mod.kizu",
        "pub fn add_bonus(x: i64) -> i64 {\n"
        "    return x - 100;\n"
        "}\n\n"
        "pub fn double_val(x: i64) -> i64 {\n"
        "    return x * 2;\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode != 0, "buggy function must fail test"
    assert parse_trace(trace_raw) == (total - 1, 1, 0), f"buggy run trace mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode != 0, "failed test must NOT be cached on retry"
    assert parse_trace(trace_raw) == (total - 1, 1, 0), f"buggy retry trace mismatch: {trace_raw}"
    time.sleep(0.05)
    write_file(
        pkg / "src/math_mod/math_mod.kizu",
        "pub fn add_bonus(x: i64) -> i64 {\n"
        "    return x + 30;\n"
        "}\n\n"
        "pub fn double_val(x: i64) -> i64 {\n"
        "    return x * 2;\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"fixed function failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (total - 1, 1, 0), f"fix rerun trace mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (total, 0, 0), f"post-fix noop mismatch: {trace_raw}"
    print("case 3 (fail never cached + fix recache): ok", flush=True)

    time.sleep(0.05)
    write_file(pkg / "data.txt", "tampered-payload")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode != 0, "@embed_file content change must invalidate and fail"
    assert parse_trace(trace_raw) == (total - 1, 1, 0), f"embed change trace mismatch: {trace_raw}"
    time.sleep(0.05)
    write_file(pkg / "data.txt", "expected-payload")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"restored embed failed:\n{res.stderr}"
    print("case 3b (@embed_file invalidation): ok", flush=True)

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--no-cache"])
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, total, 0), f"--no-cache must force full run: {trace_raw}"
    print("case 5 (--no-cache): ok", flush=True)

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--opt"])
    assert res.returncode == 0, f"--opt cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, total, 0), f"--opt must not hit default cache: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--opt"])
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (total, 0, 0), f"--opt noop mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_math_a"])
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 1, 0), f"--filter t_math_a cold mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_math_a"])
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 0, 0), f"--filter t_math_a noop mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_str_greet"])
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 1, 0), f"--filter t_str_greet must not hit t_math_a cache: {trace_raw}"
    print("case 6 (--opt and --filter isolation): ok", flush=True)

    for cf in list_test_cache_files(cache):
        cf.write_bytes(b"CORRUPTED_GARBAGE_BYTES_12345")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"corrupted cache caused crash:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, total, 0), f"corrupted cache must fallback to full run: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (total, 0, 0), f"recovered cache noop mismatch: {trace_raw}"

    for cf in list_test_cache_files(cache):
        raw = cf.read_bytes()
        cf.write_bytes(raw[:len(raw) // 2])
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, total, 0), f"truncated cache must fallback to full run: {trace_raw}"
    print("case 7 (corrupted & truncated cache fallback): ok", flush=True)


def test_impure_soundness_cases(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "impure_pkg"
    cache = tmp / "impure_cache"
    cache.mkdir(parents=True, exist_ok=True)
    ext_file = tmp / "external_state.txt"
    write_file(ext_file, "ok-value")
    write_file(pkg / "kizu.toml", '[package]\nname = "impure_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        pkg / "src/mixed/mixed_test.kizu",
        "import std::fs;\n"
        "import std::io;\n"
        "import std::mem;\n"
        "import std::process;\n"
        "import std::testing;\n\n"
        'extern "c" fn abs(x: i32) -> i32\n\n'
        "fn add_one(x: i64) -> i64 {\n"
        "    return x + 1;\n"
        "}\n\n"
        "fn apply_cb(f: fn(i64) -> i64, x: i64) -> i64 {\n"
        "    return f(x);\n"
        "}\n\n"
        'test "t_pure_1" {\n'
        "    testing::expect_equal<i64>(42, add_one(41));\n"
        "}\n\n"
        'test "t_pure_2" {\n'
        "    testing::expect_equal<i64>(100, 50 + 50);\n"
        "}\n\n"
        'test "t_impure_fs" {\n'
        "    region r(mem::page_backing()) {\n"
        "        let stdio = io::blocking();\n"
        "        let alloc = mem::region_allocator(var r);\n"
        f'        let text = try fs::read_file_alloc(stdio, alloc, "{ext_file}", mem::Limit::Bytes(1024));\n'
        "        defer text.deinit(alloc);\n"
        '        testing::expect_equal<[]u8>("ok-value", text.as_bytes());\n'
        "    }\n"
        "}\n\n"
        'test "t_impure_env" {\n'
        '    if process::env("KIZU_TEST_IMPURE_TOKEN") |val| {\n'
        '        testing::expect_equal<[]u8>("allow", val);\n'
        "    } else {\n"
        '        testing::fail("missing env token");\n'
        "    }\n"
        "}\n\n"
        'test "t_impure_unsafe" {\n'
        "    var buf = [4]u8{ 1, 2, 3, 4 };\n"
        "    let view = buf.as_bytes();\n"
        "    let p = ptr_of(view);\n"
        "    let v = unsafe ptr_read(p);\n"
        "    testing::expect_equal<u8>(1, v);\n"
        "}\n\n"
        'test "t_impure_indirect" {\n'
        "    let got = apply_cb(add_one, 9);\n"
        "    testing::expect_equal<i64>(10, got);\n"
        "}\n\n"
        'test "t_impure_extern" {\n'
        "    let got = unsafe abs(-7);\n"
        "    testing::expect_equal<i32>(7, got);\n"
        "}\n\n"
        'test "t_impure_seed" {\n'
        "    let s = testing::seed();\n"
        "    testing::expect(s == s);\n"
        "}\n",
    )

    good_env = {"KIZU_TEST_IMPURE_TOKEN": "allow"}
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=good_env)
    assert res.returncode == 0, f"impure cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 8, 6), f"impure cold trace mismatch: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=good_env)
    assert res.returncode == 0, f"impure warm failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (2, 6, 6), f"impure warm must skip 2 pure & rerun 6 impure: {trace_raw}"

    write_file(ext_file, "changed-external-value")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=good_env)
    assert res.returncode != 0, "external file mutation must cause immediate FAIL (0 false skips)"
    assert parse_trace(trace_raw) == (2, 6, 6), f"external file mutation trace mismatch: {trace_raw}"

    write_file(ext_file, "ok-value")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env={"KIZU_TEST_IMPURE_TOKEN": "deny"})
    assert res.returncode != 0, "env var mutation must cause immediate FAIL (0 false skips)"
    assert parse_trace(trace_raw) == (2, 6, 6), f"env mutation trace mismatch: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=good_env)
    assert res.returncode == 0, f"restored impure failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (2, 6, 6)
    print("case 4 (impure fs/env/unsafe/indirect/extern/seed 0 false skips): ok", flush=True)


def run_synthetic_benchmark(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "bench_pkg"
    cache = tmp / "bench_cache"
    cache.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "bench_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')

    num_mods = 50
    tests_per_mod = 4
    total_tests = num_mods * tests_per_mod

    for m in range(num_mods):
        mod_name = f"m{m:02d}"
        write_file(
            pkg / f"src/{mod_name}/{mod_name}.kizu",
            f"pub fn work_{m}(n: i64) -> i64 {{\n"
            f"    var acc: i64 = {m + 1};\n"
            f"    var i: i64 = 0;\n"
            f"    while i < n {{\n"
            f"        acc = acc + (i * 3 + 1);\n"
            f"        i = i + 1;\n"
            f"    }}\n"
            f"    return acc;\n"
            f"}}\n",
        )
        tlines = ["import std::testing;\n"]
        for t in range(tests_per_mod):
            n = 100 + t * 50
            tlines.append(
                f'test "{mod_name}_case_{t}" {{\n'
                f"    let got = work_{m}({n});\n"
                f"    testing::expect(got > {m});\n"
                f"}}\n"
            )
        write_file(pkg / f"src/{mod_name}/{mod_name}_test.kizu", "\n".join(tlines))

    res, trace_cold, cold_ms = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"bench cold failed:\n{res.stderr}"
    assert parse_trace(trace_cold) == (0, total_tests, 0), f"bench cold trace: {trace_cold}"

    cfiles = list_test_cache_files(cache)
    assert len(cfiles) == 1
    cache_bytes = cfiles[0].stat().st_size

    time.sleep(0.05)
    res, trace_noop, noop_ms = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"bench noop failed:\n{res.stderr}"
    assert parse_trace(trace_noop) == (total_tests, 0, 0), f"bench noop trace: {trace_noop}"

    time.sleep(0.05)
    write_file(
        pkg / "src/m00/m00.kizu",
        "pub fn work_0(n: i64) -> i64 {\n"
        "    var acc: i64 = 7;\n"
        "    var i: i64 = 0;\n"
        "    while i < n {\n"
        "        acc = acc + (i * 5 + 2);\n"
        "        i = i + 1;\n"
        "    }\n"
        "    return acc;\n"
        "}\n",
    )
    res, trace_edit, edit_ms = run_test(kizu, lib_dir, cache, str(pkg))
    assert res.returncode == 0, f"bench edit failed:\n{res.stderr}"
    assert parse_trace(trace_edit) == (total_tests - tests_per_mod, tests_per_mod, 0), f"bench edit trace: {trace_edit}"
    cache_bytes_after = list_test_cache_files(cache)[0].stat().st_size

    print(
        f"BENCH 50mod/{total_tests}tests: cold={cold_ms:.1f}ms noop={noop_ms:.1f}ms "
        f"1-body-edit={edit_ms:.1f}ms cache={cache_bytes}B ({cache_bytes / 1024.0:.2f} KiB) "
        f"after_edit={cache_bytes_after}B ({cache_bytes_after / 1024.0:.2f} KiB)",
        flush=True,
    )


def main() -> int:
    repo = Path(__file__).resolve().parents[2]
    kizu = sys.argv[1] if len(sys.argv) > 1 else str(repo / "target/seed/stage1/bin/kizu")
    lib_dir = str(repo / "lib/kizu")
    assert Path(kizu).exists(), f"missing compiler binary: {kizu}"
    with tempfile.TemporaryDirectory(prefix="kizu-selective-test-") as raw_tmp:
        tmp = Path(raw_tmp)
        test_pure_core_cases(kizu, lib_dir, tmp)
        test_impure_soundness_cases(kizu, lib_dir, tmp)
        run_synthetic_benchmark(kizu, lib_dir, tmp)
    print("check_test_selective_cache: ALL CASES PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
