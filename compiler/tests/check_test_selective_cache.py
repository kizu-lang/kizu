import os
from pathlib import Path
import re
import shutil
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
    cwd: str | None = None,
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
            cwd=cwd,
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


def test_r1_soundness_regressions(kizu: str, lib_dir: str, tmp: Path) -> None:
    c1_pkg = tmp / "c1_pkg"
    c1_cache = tmp / "c1_cache"
    c1_cache.mkdir(parents=True, exist_ok=True)
    write_file(c1_pkg / "kizu.toml", '[package]\nname = "c1_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        c1_pkg / "src/layout/layout.kizu",
        "pub struct Pair<T> {\n"
        "    pub a: T,\n"
        "    pub b: u8,\n"
        "}\n\n"
        "pub struct Outer {\n"
        "    pub p: ?Pair<i64>,\n"
        "    pub xs: [4]Pair<i64>,\n"
        "}\n\n"
        "pub union Choice<T> {\n"
        "    A(T),\n"
        "    B(u8),\n"
        "}\n\n"
        "pub struct ChoiceWrap {\n"
        "    pub c: ?Choice<i64>,\n"
        "}\n",
    )
    write_file(
        c1_pkg / "src/layout/layout_test.kizu",
        "import std::mem;\n"
        "import std::testing;\n\n"
        'test "t_outer_size" {\n'
        "    testing::expect_equal<usize>(88, mem::size_of<Outer>());\n"
        "}\n\n"
        'test "t_opt_pair_size" {\n'
        "    testing::expect_equal<usize>(24, mem::size_of<?Pair<i64>>());\n"
        "}\n\n"
        'test "t_opt_choice_size" {\n'
        "    testing::expect_equal<usize>(24, mem::size_of<ChoiceWrap>());\n"
        "}\n\n"
        'test "t_unrelated_pure" {\n'
        "    testing::expect_equal<i64>(9, 4 + 5);\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c1_cache, str(c1_pkg))
    assert res.returncode == 0, f"C1 cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 4, 0), f"C1 cold trace mismatch: {trace_raw}"
    time.sleep(0.05)
    res, trace_raw, _ = run_test(kizu, lib_dir, c1_cache, str(c1_pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (4, 0, 0), f"C1 noop trace mismatch: {trace_raw}"
    time.sleep(0.05)
    write_file(
        c1_pkg / "src/layout/layout.kizu",
        "pub struct Pair<T> {\n"
        "    pub a: T,\n"
        "    pub b: u8,\n"
        "    pub c: i64,\n"
        "}\n\n"
        "pub struct Outer {\n"
        "    pub p: ?Pair<i64>,\n"
        "    pub xs: [4]Pair<i64>,\n"
        "}\n\n"
        "pub union Choice<T> {\n"
        "    A(T),\n"
        "    B(u8),\n"
        "}\n\n"
        "pub struct ChoiceWrap {\n"
        "    pub c: ?Choice<i64>,\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c1_cache, str(c1_pkg))
    assert res.returncode != 0, "C1: Pair<T> field addition must invalidate wrapped ?Pair<i64>/[4]Pair<i64> size_of tests"
    assert parse_trace(trace_raw) == (2, 2, 0), f"C1 Pair edit trace mismatch: {trace_raw}"
    time.sleep(0.05)
    write_file(
        c1_pkg / "src/layout/layout.kizu",
        "pub struct Pair<T> {\n"
        "    pub a: T,\n"
        "    pub b: u8,\n"
        "}\n\n"
        "pub struct Outer {\n"
        "    pub p: ?Pair<i64>,\n"
        "    pub xs: [4]Pair<i64>,\n"
        "}\n\n"
        "pub union Choice<T> {\n"
        "    A([4]T),\n"
        "    B(u8),\n"
        "}\n\n"
        "pub struct ChoiceWrap {\n"
        "    pub c: ?Choice<i64>,\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c1_cache, str(c1_pkg))
    assert res.returncode != 0, "C1: Choice<T> payload change must invalidate wrapped ?Choice<i64> size_of test"
    assert parse_trace(trace_raw) == (3, 1, 0), f"C1 Choice edit trace mismatch: {trace_raw}"
    print("case R1-C1 (wrapped generic struct/union invalidation): ok", flush=True)

    c2_a = tmp / "c2_wt_a"
    c2_b = tmp / "c2_wt_b"
    c2_cache = tmp / "c2_cache"
    c2_cache.mkdir(parents=True, exist_ok=True)
    for wt in (c2_a, c2_b):
        write_file(wt / "kizu.toml", '[package]\nname = "c2_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
        write_file(
            wt / "src/m/m.kizu",
            "pub fn val() -> i64 {\n"
            "    return 42;\n"
            "}\n",
        )
        write_file(
            wt / "src/m/m_test.kizu",
            "import std::testing;\n\n"
            'test "t_val" {\n'
            "    testing::expect_equal<i64>(42, val());\n"
            "}\n",
        )
    res, trace_raw, _ = run_test(kizu, lib_dir, c2_cache, ".", cwd=str(c2_a))
    assert res.returncode == 0, f"C2 cold in wt_a failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 1, 0), f"C2 cold trace mismatch: {trace_raw}"
    time.sleep(0.05)
    write_file(
        c2_a / "src/m/m.kizu",
        "pub fn val() -> i64 {\n"
        "    return 999;\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c2_cache, str(c2_a), cwd=str(c2_b))
    assert res.returncode != 0, "C2: broken wt_a tested from identical wt_b cwd must NOT false-Noop"
    assert parse_trace(trace_raw) == (0, 1, 0), f"C2 cross-cwd trace mismatch: {trace_raw}"
    print("case R1-C2 (cross-worktree relative path snapshot isolation): ok", flush=True)

    c3a_pkg = tmp / "c3a_pkg"
    c3a_cache = tmp / "c3a_cache"
    c3a_cache.mkdir(parents=True, exist_ok=True)
    write_file(c3a_pkg / "kizu.toml", '[package]\nname = "c3a_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        c3a_pkg / "src/early/early_test.kizu",
        "import std::testing;\n\n"
        'extern "c" fn exit(code: i32) -> void\n\n'
        'test "a_impure_early_exit" {\n'
        "    unsafe exit(0);\n"
        "}\n\n"
        'test "b_pure_broken" {\n'
        '    testing::fail("MUST FAIL");\n'
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c3a_cache, str(c3a_pkg))
    assert res.returncode != 0, "C3a: b_pure_broken must fail even with preceding impure exit(0)"
    assert parse_trace(trace_raw) == (0, 2, 1), f"C3a run1 trace mismatch: {trace_raw}"
    time.sleep(0.05)
    write_file(
        c3a_pkg / "src/early/early_test.kizu",
        "import std::testing;\n\n"
        'extern "c" fn exit(code: i32) -> void\n\n'
        'test "a_impure_early_exit" {\n'
        "    if false {\n"
        "        unsafe exit(0);\n"
        "    }\n"
        "}\n\n"
        'test "b_pure_broken" {\n'
        '    testing::fail("MUST FAIL");\n'
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c3a_cache, str(c3a_pkg))
    assert res.returncode != 0, "C3a: b_pure_broken must NEVER be cached after prior early exit"
    assert parse_trace(trace_raw) == (0, 2, 1), f"C3a run2 trace mismatch: {trace_raw}"

    c3b_pkg = tmp / "c3b_pkg"
    c3b_cache = tmp / "c3b_cache"
    c3b_cache.mkdir(parents=True, exist_ok=True)
    write_file(c3b_pkg / "kizu.toml", '[package]\nname = "c3b_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        c3b_pkg / "src/early/early_test.kizu",
        "import std::testing;\n\n"
        'extern "c" fn exit(code: i32) -> void\n\n'
        'test "a_impure_early_exit" {\n'
        "    unsafe exit(0);\n"
        "}\n\n"
        'test "b_pure_ok" {\n'
        "    testing::expect_equal<i64>(2, 1 + 1);\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c3b_cache, str(c3b_pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 2, 1), f"C3b run1 trace mismatch: {trace_raw}"
    assert len(list_test_cache_files(c3b_cache)) == 0, "C3b: early exit(0) without sentinel must NOT save cache"
    time.sleep(0.05)
    write_file(
        c3b_pkg / "src/early/early_test.kizu",
        "import std::testing;\n\n"
        'extern "c" fn exit(code: i32) -> void\n\n'
        'test "a_impure_early_exit" {\n'
        "    if false {\n"
        "        unsafe exit(0);\n"
        "    }\n"
        "}\n\n"
        'test "b_pure_ok" {\n'
        "    testing::expect_equal<i64>(2, 1 + 1);\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, c3b_cache, str(c3b_pkg))
    assert res.returncode == 0, f"C3b run2 failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 2, 1), f"C3b run2 must not have cached b_pure_ok: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, c3b_cache, str(c3b_pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 1, 1), f"C3b run3 must cache b_pure_ok after sentinel completion: {trace_raw}"
    print("case R1-C3 (early exit(0) sentinel & pure-before-impure isolation): ok", flush=True)

    h1_pkg = tmp / "h1_pkg"
    h1_cache = tmp / "h1_cache"
    h1_cache.mkdir(parents=True, exist_ok=True)
    write_file(h1_pkg / "kizu.toml", '[package]\nname = "h1_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        h1_pkg / "src/aslr/aslr_test.kizu",
        "import std::mem;\n"
        "import std::testing;\n"
        "import std::unicode;\n\n"
        "fn touch_fixed_backing(var view: []u8) -> i64 {\n"
        "    region r(mem::fixed_backing(var view)) {\n"
        "        return r.chunk_count();\n"
        "    }\n"
        "}\n\n"
        "fn touch_fixed_buffer(var view: []u8) -> void {\n"
        "    let _ = mem::fixed_buffer(var view);\n"
        "    return;\n"
        "}\n\n"
        'test "t_fixed_backing_impure" {\n'
        "    var buf = [128]u8{};\n"
        "    let c = touch_fixed_backing(var buf.as_mut_bytes());\n"
        "    testing::expect(c >= 0 and buf[16] == buf[16]);\n"
        "}\n\n"
        'test "t_fixed_buffer_impure" {\n'
        "    var buf = [128]u8{};\n"
        "    touch_fixed_buffer(var buf.as_mut_bytes());\n"
        "    testing::expect(buf[0] == buf[0]);\n"
        "}\n\n"
        'test "t_slab_impure" {\n'
        "    var s = mem::slab(mem::page_backing());\n"
        "    defer s.deinit();\n"
        "    testing::expect_equal<i64>(0, s.slab_count());\n"
        "}\n\n"
        'test "t_unicode_pure" {\n'
        '    if unicode::decode("abc", 0) |dec| {\n'
        "        testing::expect_equal<i64>(1, dec.width);\n"
        "    } else {\n"
        '        testing::fail("decode failed");\n'
        "    }\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, h1_cache, str(h1_pkg))
    assert res.returncode == 0, f"H1 cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 4, 3), f"H1 cold must mark fixed_backing/fixed_buffer/slab impure: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, h1_cache, str(h1_pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 3, 3), f"H1 warm must cache only t_unicode_pure: {trace_raw}"
    print("case R1-H1 (fixed_backing/fixed_buffer/slab impure + unicode pure): ok", flush=True)

    h2_pkg = tmp / "h2_pkg"
    h2_cache = tmp / "h2_cache"
    h2_cache.mkdir(parents=True, exist_ok=True)
    write_file(h2_pkg / "kizu.toml", '[package]\nname = "h2_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        h2_pkg / "src/defu/defu_test.kizu",
        "import std::testing;\n\n"
        "fn safe_noop() -> void {\n"
        "    return;\n"
        "}\n\n"
        "unsafe fn unsafe_noop() -> void {\n"
        "    return;\n"
        "}\n\n"
        'test "t_defer_unsafe_impure" {\n'
        "    defer unsafe unsafe_noop();\n"
        "    testing::expect(true);\n"
        "}\n\n"
        'test "t_defer_safe_pure" {\n'
        "    defer safe_noop();\n"
        "    testing::expect_equal<i64>(3, 1 + 2);\n"
        "}\n",
    )
    res, trace_raw, _ = run_test(kizu, lib_dir, h2_cache, str(h2_pkg))
    assert res.returncode == 0, f"H2 cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 2, 1), f"H2 cold must mark defer unsafe impure: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, h2_cache, str(h2_pkg))
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 1, 1), f"H2 warm must cache only safe defer test: {trace_raw}"
    print("case R1-H2 (defer unsafe marked impure): ok", flush=True)

    m1_pkg = tmp / "m1_pkg"
    m1_cache = tmp / "m1_cache"
    m1_cache.mkdir(parents=True, exist_ok=True)
    write_file(m1_pkg / "kizu.toml", '[package]\nname = "m1_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        m1_pkg / "src/m1/m1_test.kizu",
        "import std::testing;\n\n"
        'test "t_m1" {\n'
        "    testing::expect_equal<i64>(7, 3 + 4);\n"
        "}\n",
    )
    unnorm_lib_dir = str(Path(lib_dir).parent / "kizu" / ".." / "kizu")
    res, trace_raw, _ = run_test(kizu, unnorm_lib_dir, m1_cache, str(m1_pkg))
    assert res.returncode == 0, f"M1 unnormalized KIZU_LIB_DIR cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 1, 0), f"M1 cold trace mismatch: {trace_raw}"
    time.sleep(0.05)
    res, trace_raw, _ = run_test(kizu, lib_dir, m1_cache, str(m1_pkg))
    assert res.returncode == 0, f"M1 normalized KIZU_LIB_DIR warm failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (1, 0, 0), f"M1 normalized KIZU_LIB_DIR must hit same cache slot: {trace_raw}"
    print("case R1-M1 (unnormalized KIZU_LIB_DIR normalization): ok", flush=True)


def test_virtual_io_mixed_cache(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "vio_mixed_pkg"
    cache = tmp / "vio_mixed_cache"
    cache.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "vio_mixed_pkg"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    calc_path = pkg / "src/calc/calc.kizu"
    test_path = pkg / "src/calc/calc_test.kizu"

    def write_calc(delta: int) -> None:
        write_file(
            calc_path,
            f"pub fn compute(x: i64) -> i64 {{\n"
            f"    return x * 3 + {delta};\n"
            f"}}\n",
        )

    def write_tests(expected_pure: int, virtual_payload: str, virtual_fail: bool = False) -> None:
        extra_fail = '    testing::fail("forced virtual failure");\n' if virtual_fail else ""
        write_file(
            test_path,
            "import std::fs;\n"
            "import std::mem;\n"
            "import std::process;\n"
            "import std::testing;\n"
            "import std::time;\n\n"
            'test "t_pure_calc" {\n'
            f"    testing::expect_equal<i64>({expected_pure}, compute(4));\n"
            "}\n\n"
            'test "t_virtual_io" {\n'
            "    let allocator = mem::page_allocator();\n"
            "    var state = try testing::virtual_io_new(allocator, time::instant(10), time::unix(100));\n"
            "    defer state.deinit(allocator);\n"
            "    let handle = testing::virtual_io(var state);\n"
            "    try testing::advance(handle, time::millis(5));\n"
            "    time::sleep(handle, time::millis(3));\n"
            "    testing::expect_equal<i64>(18, time::monotonic_millis(handle));\n"
            "    try testing::inject_fs(handle, 0, testing::FsFault::ShortWrite(2));\n"
            f'    try fs::write_file_atomic_alloc(handle, allocator, "/item", "{virtual_payload}");\n'
            '    let out = try fs::read_file_alloc(handle, allocator, "/item", mem::Limit::Unlimited);\n'
            "    defer out.deinit(allocator);\n"
            f'    testing::expect_equal<[]u8>("{virtual_payload}", out.as_bytes());\n'
            + extra_fail
            + "}\n\n"
            'test "t_env_real" {\n'
            '    if process::env("KIZU_VIO_CACHE_TOKEN") |val| {\n'
            '        testing::expect_equal<[]u8>("active", val);\n'
            "    } else {\n"
            '        testing::fail("missing token");\n'
            "    }\n"
            "}\n",
        )

    env_ok = {"KIZU_VIO_CACHE_TOKEN": "active"}
    write_calc(1)
    write_tests(13, "hello")

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0, f"vio mixed cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 3, 2), f"vio mixed cold trace mismatch: {trace_raw}"
    cfiles = list_test_cache_files(cache)
    assert len(cfiles) == 1 and cfiles[0].read_bytes()[:8] == b"KZTCK001", f"unexpected cache format: {cfiles}"

    time.sleep(0.05)
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0, f"vio mixed warm failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (1, 2, 2), f"vio mixed warm trace mismatch: {trace_raw}"

    time.sleep(0.05)
    write_tests(13, "updated-payload")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0, f"vio-only edit failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (1, 2, 2), f"vio-only edit must keep pure test cached: {trace_raw}"

    time.sleep(0.05)
    write_calc(2)
    write_tests(14, "updated-payload")
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0, f"pure dep edit failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 3, 2), f"pure dep edit must rerun pure test: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 2, 2), f"post-pure-edit warm mismatch: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--no-cache"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 3, 2), f"--no-cache mismatch: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_pure_calc"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 1, 0), f"--filter pure cold mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_pure_calc"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 0, 0), f"--filter pure warm mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_virtual_io"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 1, 1), f"--filter virtual cold mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--filter", "t_virtual_io"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 1, 1), f"--filter virtual warm must rerun: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--seed", "101"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 3, 2), f"--seed 101 cold mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--seed", "101"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 2, 2), f"--seed 101 warm mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=["--seed", "202"], extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 3, 2), f"--seed 202 must isolate cache: {trace_raw}"

    for opt_flag in ("--opt", "--opt=size"):
        res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=[opt_flag], extra_env=env_ok)
        assert res.returncode == 0, f"{opt_flag} cold failed:\n{res.stderr}"
        assert parse_trace(trace_raw) == (0, 3, 2), f"{opt_flag} cold mismatch: {trace_raw}"
        res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_args=[opt_flag], extra_env=env_ok)
        assert res.returncode == 0
        assert parse_trace(trace_raw) == (1, 2, 2), f"{opt_flag} warm mismatch: {trace_raw}"

    res, trace_raw, _ = run_test(kizu, lib_dir, cache, str(pkg), extra_env={"KIZU_VIO_CACHE_TOKEN": "bad"})
    assert res.returncode != 0, "env change must fail even with cached pure test"
    assert parse_trace(trace_raw) == (1, 2, 2), f"env failure trace mismatch: {trace_raw}"

    fail_cache = tmp / "vio_fail_cache"
    fail_cache.mkdir(parents=True, exist_ok=True)
    time.sleep(0.05)
    write_tests(14, "updated-payload", virtual_fail=True)
    res, trace_raw, _ = run_test(kizu, lib_dir, fail_cache, str(pkg), extra_env=env_ok)
    assert res.returncode != 0, "failing virtual test must fail"
    assert parse_trace(trace_raw) == (0, 3, 2), f"failing virtual run trace mismatch: {trace_raw}"
    assert len(list_test_cache_files(fail_cache)) == 0, "failed run must not save cache file"
    time.sleep(0.05)
    write_tests(14, "updated-payload", virtual_fail=False)
    res, trace_raw, _ = run_test(kizu, lib_dir, fail_cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (0, 3, 2), f"post-failure run must not hit failed cache: {trace_raw}"

    std_copy = tmp / "std_copy"
    shutil.copytree(lib_dir, std_copy)
    std_cache = tmp / "vio_std_cache"
    std_cache.mkdir(parents=True, exist_ok=True)
    res, trace_raw, _ = run_test(kizu, str(std_copy), std_cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0, f"std copy cold failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 3, 2), f"std copy cold mismatch: {trace_raw}"
    res, trace_raw, _ = run_test(kizu, str(std_copy), std_cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0
    assert parse_trace(trace_raw) == (1, 2, 2), f"std copy warm mismatch: {trace_raw}"
    time.sleep(0.05)
    testing_mod = std_copy / "std/src/testing/testing.kizu"
    original_std = testing_mod.read_text(encoding="utf-8")
    testing_mod.write_text(
        original_std.replace("if !condition {", "if !(condition) {"),
        encoding="utf-8",
    )
    res, trace_raw, _ = run_test(kizu, str(std_copy), std_cache, str(pkg), extra_env=env_ok)
    assert res.returncode == 0, f"std edit run failed:\n{res.stderr}"
    assert parse_trace(trace_raw) == (0, 3, 2), f"std change must invalidate cached pure test: {trace_raw}"
    print("case VIO-MIXED (pure + VirtualIo + env selective cache & KZTCK001): ok", flush=True)


def main() -> int:
    repo = Path(__file__).resolve().parents[2]
    kizu = sys.argv[1] if len(sys.argv) > 1 else str(repo / "target/seed/stage1/bin/kizu")
    lib_dir = str(repo / "lib/kizu")
    assert Path(kizu).exists(), f"missing compiler binary: {kizu}"
    with tempfile.TemporaryDirectory(prefix="kizu-selective-test-") as raw_tmp:
        tmp = Path(raw_tmp)
        test_pure_core_cases(kizu, lib_dir, tmp)
        test_impure_soundness_cases(kizu, lib_dir, tmp)
        test_r1_soundness_regressions(kizu, lib_dir, tmp)
        test_virtual_io_mixed_cache(kizu, lib_dir, tmp)
        run_synthetic_benchmark(kizu, lib_dir, tmp)
    print("check_test_selective_cache: ALL CASES PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
