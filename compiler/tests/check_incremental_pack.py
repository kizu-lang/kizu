import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def list_cache_files(cache_dir: Path) -> list:
    out = []
    if not cache_dir.exists():
        return out
    for root, _, names in os.walk(cache_dir):
        for name in names:
            p = Path(root) / name
            if p.is_file():
                out.append(str(p.relative_to(cache_dir)))
    return sorted(out)


def run_check(kizu: str, lib_dir: str, cache_dir: Path, target: str, cwd: Path | None = None, timeout_s: int = 120):
    trace_fd, trace_path = tempfile.mkstemp(prefix="kizu-check-trace-")
    os.close(trace_fd)
    try:
        env = {
            **os.environ,
            "KIZU_LIB_DIR": lib_dir,
            "KIZU_CACHE_DIR": str(cache_dir),
            "KIZU_CHECK_TRACE_FILE": trace_path,
        }
        res = subprocess.run(
            [kizu, "check", target],
            env=env,
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        trace = Path(trace_path).read_text(encoding="utf-8").strip() if Path(trace_path).exists() else ""
        return res, trace
    finally:
        Path(trace_path).unlink(missing_ok=True)


def run_build(kizu: str, lib_dir: str, cache_dir: Path, pkg: Path, out_bin: Path, timeout_s: int = 120):
    env = {**os.environ, "KIZU_LIB_DIR": lib_dir, "KIZU_CACHE_DIR": str(cache_dir)}
    return subprocess.run(
        [kizu, "build", "--target", "native", "-o", str(out_bin), str(pkg)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )


def compare_warm_cold(
    kizu: str,
    lib_dir: str,
    warm_cache: Path,
    tmp: Path,
    target: str,
    label: str,
    expect_code: int,
    expect_err: str = "",
    expect_trace: str | tuple = "",
    cwd: Path | None = None,
):
    time.sleep(0.08)
    warm, warm_trace = run_check(kizu, lib_dir, warm_cache, target, cwd=cwd)
    cold_cache = tmp / "cold-cache"
    shutil.rmtree(cold_cache, ignore_errors=True)
    cold_cache.mkdir(parents=True, exist_ok=True)
    for seed in warm_cache.glob("compiler-digest-*.v1"):
        shutil.copy2(seed, cold_cache / seed.name)
    cold, cold_trace = run_check(kizu, lib_dir, cold_cache, target, cwd=cwd)
    assert warm.returncode == cold.returncode, (
        f"{label}: exit mismatch warm={warm.returncode} cold={cold.returncode} (warm_trace={warm_trace!r})\n"
        f"warm stderr:\n{warm.stderr}\ncold stderr:\n{cold.stderr}"
    )
    assert warm.stdout == cold.stdout, (
        f"{label}: stdout mismatch\nwarm:\n{warm.stdout}\ncold:\n{cold.stdout}"
    )
    assert warm.stderr == cold.stderr, (
        f"{label}: stderr mismatch\nwarm:\n{warm.stderr}\ncold:\n{cold.stderr}"
    )
    assert cold.returncode == expect_code, (
        f"{label}: expected exit {expect_code}, got {cold.returncode}\nstderr:\n{cold.stderr}"
    )
    if expect_err:
        assert expect_err in cold.stderr, (
            f"{label}: expected {expect_err!r} in stderr:\n{cold.stderr}"
        )
    assert cold_trace == "cold", f"{label}: expected cold trace 'cold', got {cold_trace!r}"
    if expect_trace:
        allowed = (expect_trace,) if isinstance(expect_trace, str) else expect_trace
        assert warm_trace in allowed, (
            f"{label}: expected warm trace in {allowed!r}, got {warm_trace!r}"
        )
    print(f"check_incremental_pack: {label} ok (code={cold.returncode}, trace={warm_trace})", flush=True)
    return warm, warm_trace


def assert_pack_invariants(cache_dir: Path, label: str) -> list:
    files = list_cache_files(cache_dir)
    for rel in files:
        base = os.path.basename(rel)
        assert not base.startswith("stub-"), f"{label}: unexpected legacy stub file {rel}"
        assert not base.startswith("std-file-"), f"{label}: unexpected legacy std-file {rel}"
        assert not base.endswith(".tmp"), f"{label}: leaked temp file {rel}"
    check_packs = [cache_dir / f for f in files if os.path.basename(f).startswith("check-")]
    std_packs = [cache_dir / f for f in files if os.path.basename(f).startswith("std-iface-")]
    assert len(check_packs) == 1, f"{label}: expected 1 check pack, got {check_packs}"
    assert check_packs[0].read_bytes()[:8] == b"KZCPK001", f"{label}: bad check pack magic"
    if std_packs:
        assert len(std_packs) == 1, f"{label}: expected 1 std pack, got {std_packs}"
        assert std_packs[0].read_bytes()[:8] == b"KZSPK001", f"{label}: bad std pack magic"
    return files


def exercise_core(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "app"
    warm_cache = tmp / "warm-cache"
    warm_cache.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "app"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')

    def write_base():
        write_file(
            pkg / "src/leaf/leaf.kizu",
            "pub type Month = i64 where 1..=12;\n\n"
            "pub struct LeafData {\n"
            "    pub tag: i64,\n"
            "}\n\n"
            "fn priv_helper(x: i64) -> i64 {\n"
            "    return x + 10;\n"
            "}\n\n"
            "pub fn compute(x: i64) -> i64 {\n"
            "    return priv_helper(x) * 2;\n"
            "}\n",
        )
        write_file(
            pkg / "src/mid/mid.kizu",
            "import app::leaf;\n\n"
            "pub struct Item {\n"
            "    pub month: leaf::Month,\n"
            "    pub data: leaf::LeafData,\n"
            "    pub value: i64,\n"
            "}\n\n"
            "pub fn make_item(v: i64) -> Item {\n"
            "    let m: leaf::Month = 6;\n"
            "    return Item { month: m, data: leaf::LeafData { tag: 1 }, value: leaf::compute(v) };\n"
            "}\n",
        )
        write_file(
            pkg / "src/pred_dep/pred_dep.kizu",
            "pub fn check_even(x: u64) -> bool {\n"
            "    return x % 2 == 0;\n"
            "}\n",
        )
        write_file(
            pkg / "src/pred/pred.kizu",
            "import app::pred_dep;\n\n"
            "fn is_even(x: u64) -> bool {\n"
            "    return pred_dep::check_even(x);\n"
            "}\n\n"
            "pub type EvenU64 = u64 where is_even;\n\n"
            "pub fn make_even() -> EvenU64 {\n"
            "    return 4;\n"
            "}\n",
        )
        write_file(
            pkg / "src/ct/ct.kizu",
            "pub fn mix(x: u64, y: u64) -> u64 {\n"
            "    return x ^ y;\n"
            "}\n\n"
            "pub fn make_token(x: u64) -> u64 {\n"
            "    return x + 1;\n"
            "}\n",
        )
        write_file(
            pkg / "src/ct_caller/ct_caller.kizu",
            "import app::ct;\n"
            "import std::crypto;\n\n"
            "pub fn check_secret(k: u64) -> u64 {\n"
            "    let s = crypto::secret<u64>(k);\n"
            "    return crypto::declassify<u64>(ct::mix(s, 7));\n"
            "}\n\n"
            "pub fn relay(x: u64) -> u64 {\n"
            "    let v = ct::make_token(x);\n"
            "    if v == 99 {\n"
            "        return 1;\n"
            "    }\n"
            "    return 0;\n"
            "}\n",
        )
        write_file(
            pkg / "src/ct_src/ct_src.kizu",
            "import std::crypto;\n\n"
            "pub fn make_secret(k: u64) -> u64 {\n"
            "    return crypto::secret<u64>(k);\n"
            "}\n",
        )
        write_file(
            pkg / "src/ct_sink/ct_sink.kizu",
            "import std::crypto;\n\n"
            "pub fn consume(v: u64) -> u64 {\n"
            "    return crypto::declassify<u64>(v);\n"
            "}\n",
        )
        write_file(
            pkg / "src/ct_mid/ct_mid.kizu",
            "import app::ct_sink;\n"
            "import app::ct_src;\n"
            "import std::crypto;\n\n"
            "pub fn use_direct(k: u64) -> u64 {\n"
            "    return crypto::declassify<u64>(ct_src::make_secret(k));\n"
            "}\n\n"
            "pub fn use_three(k: u64) -> u64 {\n"
            "    let s = ct_src::make_secret(k);\n"
            "    return ct_sink::consume(s);\n"
            "}\n",
        )
        write_file(
            pkg / "src/own_helper/own_helper.kizu",
            "import std::mem;\n"
            "import std::string;\n\n"
            "pub fn touch(var r: mem::Region, var dst: string::String) -> void {\n"
            "    let _ = r.bytes_reserved();\n"
            "    let _ = dst.len();\n"
            "    return;\n"
            "}\n\n"
            "pub fn grow(var r: mem::Region, var dst: string::String) -> void {\n"
            "    dst.append_bytes(var r, \"x\");\n"
            "    return;\n"
            "}\n\n"
            "pub fn inspect(var s: string::String) -> i64 {\n"
            "    return s.len();\n"
            "}\n",
        )
        write_file(
            pkg / "src/own_caller/own_caller.kizu",
            "import app::own_helper;\n"
            "import std::mem;\n"
            "import std::string;\n\n"
            "pub fn run_own() -> i64 {\n"
            "    let page = mem::page_allocator();\n"
            "    region inner_r(mem::page_backing()) {\n"
            "        var dst = string::from_bytes_alloc(page, \"hi\") catch return 0;\n"
            "        defer dst.deinit(page);\n"
            "        own_helper::touch(var inner_r, var dst);\n"
            "        let alloc = mem::region_allocator(var inner_r);\n"
            "        var tied = string::from_bytes_alloc(alloc, \"ok\") catch return 0;\n"
            "        return own_helper::inspect(var tied) + dst.len();\n"
            "    }\n"
            "}\n",
        )
        write_file(
            pkg / "src/nested/deep/deep.kizu",
            "pub fn deep_val(x: i64) -> i64 {\n"
            "    return x + 7;\n"
            "}\n",
        )
        write_file(
            pkg / "src/nested/nested.kizu",
            "pub fn top_val() -> i64 {\n"
            "    return 3;\n"
            "}\n",
        )
        write_file(
            pkg / "src/imp_user/imp_user.kizu",
            "import app::nested;\n\n"
            "pub struct WrapLeaf {\n"
            "    pub data: app::leaf::LeafData,\n"
            "}\n\n"
            "pub fn use_implicit(x: i64) -> i64 {\n"
            "    let w = WrapLeaf { data: app::leaf::LeafData { tag: 2 } };\n"
            "    return app::leaf::compute(x) + w.data.tag + nested::top_val() + nested::deep::deep_val(x);\n"
            "}\n",
        )
        write_file(
            pkg / "src/same_line/same_line.kizu",
            "import app::pred_dep;\n"
            "import app::leaf; import app::pred;\n"
            "import app::mid;\n\n"
            "pub fn kept_pair(x: i64) -> i64 { return mid::make_item(x).value; } pub fn kept_second() -> i64 { return 2; }\n\n"
            "pub fn use_both(x: i64) -> i64 {\n"
            "    let ev = pred::make_even();\n"
            "    let ok = if pred_dep::check_even(cast<u64>(ev)) { 1 } else { 0 };\n"
            "    return leaf::compute(x) + cast<i64>(ev) + kept_pair(x) + kept_second() + ok;\n"
            "}\n",
        )
        write_file(
            pkg / "src/main.kizu",
            "import app::ct_caller;\n"
            "import app::ct_mid;\n"
            "import app::imp_user;\n"
            "import app::leaf;\n"
            "import app::mid;\n"
            "import app::own_caller;\n"
            "import app::pred;\n"
            "import app::same_line;\n\n"
            "pub fn main() -> void {\n"
            "    let item = mid::make_item(3);\n"
            "    let ev: pred::EvenU64 = 2;\n"
            "    let m: leaf::Month = 12;\n"
            "    print(item.value + item.data.tag + cast<i64>(ev) + cast<i64>(m));\n"
            "    print(ct_caller::check_secret(5) + ct_caller::relay(1));\n"
            "    print(ct_mid::use_direct(4) + ct_mid::use_three(9));\n"
            "    print(own_caller::run_own() + imp_user::use_implicit(2) + same_line::use_both(1));\n"
            "    return;\n"
            "}\n",
        )

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "base-cold", 0, expect_trace="cold")
    base_files = assert_pack_invariants(warm_cache, "base-cold")

    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "base-noop", 0, expect_trace="warm-noop")
    assert assert_pack_invariants(warm_cache, "base-noop") == base_files

    write_file(
        pkg / "src/leaf/leaf.kizu",
        "pub type Month = i64 where 1..=12;\n\n"
        "pub struct LeafData {\n"
        "    pub tag: i64,\n"
        "}\n\n"
        "fn priv_helper(x: i64) -> i64 {\n"
        "    return x + 11;\n"
        "}\n\n"
        "pub fn compute(x: i64) -> i64 {\n"
        "    return priv_helper(x) * 3;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "leaf-body-edit", 0, expect_trace="warm-closure")
    assert assert_pack_invariants(warm_cache, "leaf-body-edit") == base_files

    write_file(
        pkg / "src/mid/mid.kizu",
        "import app::leaf;\n\n"
        "pub struct Item {\n"
        "    pub month: leaf::Month,\n"
        "    pub data: leaf::LeafData,\n"
        "    pub value: i64,\n"
        "}\n\n"
        "pub fn make_item(v: i64) -> Item {\n"
        "    let m: leaf::Month = 5;\n"
        "    return Item { month: m, data: leaf::LeafData { tag: 1 }, value: leaf::compute(v) + 1 };\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "mid-body-edit", 0, expect_trace="warm-closure")
    assert assert_pack_invariants(warm_cache, "mid-body-edit") == base_files

    write_file(
        pkg / "src/main.kizu",
        "import app::ct_caller;\n"
        "import app::leaf;\n"
        "import app::mid;\n"
        "import app::pred;\n\n"
        "pub fn main() -> void {\n"
        "    let bad: i64 = true;\n"
        "    print(bad);\n"
        "    return;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "type-error", 1, expect_trace="warm-closure")

    write_file(
        pkg / "src/main.kizu",
        "import std::mem;\n"
        "import std::string;\n\n"
        "pub fn main() -> void {\n"
        "    region r(mem::page_backing()) {\n"
        "        let s = string::from_bytes(var r, \"hi\");\n"
        "        let t = move s;\n"
        "        print(s.len() + t.len());\n"
        "    }\n"
        "    return;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ownership-error", 1, expect_trace="cold-fallback")

    write_file(
        pkg / "src/main.kizu",
        "import app::leaf;\n\n"
        "pub fn main() -> void {\n"
        "    print(leaf::priv_helper(1));\n"
        "    return;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "private-fn-access", 1, "private", expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "restored-base", 0, expect_trace="warm-closure")

    write_file(
        pkg / "src/leaf/leaf.kizu",
        "pub type Month = i64 where 1..=10;\n\n"
        "pub struct LeafData {\n"
        "    pub tag: i64,\n"
        "}\n\n"
        "fn priv_helper(x: i64) -> i64 {\n"
        "    return x + 10;\n"
        "}\n\n"
        "pub fn compute(x: i64) -> i64 {\n"
        "    return priv_helper(x) * 2;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "where-interval-tightened", 1, expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "where-interval-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/pred_dep/pred_dep.kizu",
        "pub fn check_even(x: u64) -> bool {\n"
        "    return x % 4 == 0;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "where-predicate-cross-module-edit", 1, expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "where-predicate-cross-module-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/leaf/leaf.kizu",
        "pub type Month = i64 where 1..=12;\n\n"
        "pub struct LeafData {\n"
        "    pub tag: i64,\n"
        "    pub extra: i64,\n"
        "}\n\n"
        "fn priv_helper(x: i64) -> i64 {\n"
        "    return x + 10;\n"
        "}\n\n"
        "pub fn compute(x: i64) -> i64 {\n"
        "    return priv_helper(x) * 2;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "transitive-iface-struct-edit", 1, expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "transitive-iface-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/ct/ct.kizu",
        "pub fn mix(x: u64, y: u64) -> u64 {\n"
        "    if x == y {\n"
        "        return 1;\n"
        "    }\n"
        "    return 0;\n"
        "}\n\n"
        "pub fn make_token(x: u64) -> u64 {\n"
        "    return x + 1;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct2-callee-leak", 1, "secret", expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct2-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/ct/ct.kizu",
        "import std::crypto;\n\n"
        "pub fn mix(x: u64, y: u64) -> u64 {\n"
        "    return x ^ y;\n"
        "}\n\n"
        "pub fn make_token(x: u64) -> u64 {\n"
        "    return crypto::secret<u64>(x);\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct3-callee-escapes-secret", 1, "secret", expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct3-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/ct_caller/ct_caller.kizu",
        "import app::ct;\n"
        "import std::crypto;\n\n"
        "pub fn check_secret(k: u64) -> u64 {\n"
        "    let s = crypto::secret<u64>(k);\n"
        "    return crypto::declassify<u64>(ct::mix(s, 7));\n"
        "}\n\n"
        "pub fn relay(x: u64) -> u64 {\n"
        "    let s = crypto::secret<u64>(x);\n"
        "    let v = ct::make_token(s);\n"
        "    if v == 99 {\n"
        "        return 1;\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct1-caller-passes-secret", 1, "secret", expect_trace="cold-fallback")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct1-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/ct_mid/ct_mid.kizu",
        "import app::ct_sink;\n"
        "import app::ct_src;\n\n"
        "pub fn use_direct(k: u64) -> u64 {\n"
        "    if ct_src::make_secret(k) == 1 {\n"
        "        return 1;\n"
        "    }\n"
        "    return 0;\n"
        "}\n\n"
        "pub fn use_three(k: u64) -> u64 {\n"
        "    let s = ct_src::make_secret(k);\n"
        "    return ct_sink::consume(s);\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-path-a-caller-branches-escaping", 1, "secret", expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-path-a-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/ct_sink/ct_sink.kizu",
        "pub fn consume(v: u64) -> u64 {\n"
        "    if v == 1 {\n"
        "        return 1;\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-path-b-3mod-sink-leak", 1, "secret", expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-path-b-restored", 0, expect_trace="warm-noop")

    out_bin = tmp / "built-app"
    built = run_build(kizu, lib_dir, warm_cache, pkg, out_bin)
    assert built.returncode == 0, f"ct-path-c-build failed:\n{built.stderr}"
    write_file(
        pkg / "src/ct_sink/ct_sink.kizu",
        "pub fn consume(v: u64) -> u64 {\n"
        "    if v == 1 {\n"
        "        return 1;\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-path-c-after-build-sink-leak", 1, "secret", expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-path-c-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/own_helper/own_helper.kizu",
        "import std::mem;\n"
        "import std::string;\n\n"
        "pub fn touch(var r: mem::Region, var dst: string::String) -> void {\n"
        "    dst.append_bytes(var r, \"x\");\n"
        "    return;\n"
        "}\n\n"
        "pub fn grow(var r: mem::Region, var dst: string::String) -> void {\n"
        "    dst.append_bytes(var r, \"x\");\n"
        "    return;\n"
        "}\n\n"
        "pub fn inspect(var s: string::String) -> i64 {\n"
        "    return s.len();\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "alloc-summary-fn1-body-edit", 1)

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "alloc-summary-fn1-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/own_caller/own_caller.kizu",
        "import app::own_helper;\n"
        "import std::mem;\n"
        "import std::string;\n\n"
        "pub fn run_own() -> i64 {\n"
        "    let page = mem::page_allocator();\n"
        "    region inner_r(mem::page_backing()) {\n"
        "        var dst = string::from_bytes_alloc(page, \"hi\") catch return 0;\n"
        "        defer dst.deinit(page);\n"
        "        own_helper::grow(var inner_r, var dst);\n"
        "        return dst.len();\n"
        "    }\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "alloc-summary-fn2-caller-edit", 1, "cannot grow allocator-owned")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "alloc-summary-fn2-restored", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/own_caller/own_caller.kizu",
        "import app::own_helper;\n"
        "import std::mem;\n"
        "import std::string;\n\n"
        "pub fn run_own() -> i64 {\n"
        "    let page = mem::page_allocator();\n"
        "    region inner_r(mem::page_backing()) {\n"
        "        var dst = string::from_bytes_alloc(page, \"hi\") catch return 0;\n"
        "        defer dst.deinit(page);\n"
        "        own_helper::touch(var inner_r, var dst);\n"
        "        let alloc = mem::region_allocator(var inner_r);\n"
        "        var tied = string::from_bytes_alloc(alloc, \"ok2\") catch return 0;\n"
        "        return own_helper::inspect(var tied) + dst.len();\n"
        "    }\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "alloc-summary-fp-tied-alloc", 0, expect_trace="warm-closure")

    write_file(
        pkg / "src/imp_user/imp_user.kizu",
        "import app::nested;\n\n"
        "pub struct WrapLeaf {\n"
        "    pub data: app::leaf::LeafData,\n"
        "}\n\n"
        "pub fn use_implicit(x: i64) -> i64 {\n"
        "    let w = WrapLeaf { data: app::leaf::LeafData { tag: 5 } };\n"
        "    return app::leaf::compute(x) + w.data.tag + nested::top_val() + nested::deep::deep_val(x);\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "pkg-implicit-body-edit", 0, expect_trace="warm-closure")

    write_file(
        pkg / "src/nested/deep/deep.kizu",
        "pub fn deep_val(x: i64, y: i64) -> i64 {\n"
        "    return x + y;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "nested-alias-sig-broken", 1, expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "nested-alias-restored", 0, expect_trace="warm-closure")

    write_file(
        pkg / "src/leaf/leaf.kizu",
        "pub type Month = i64 where 1..=12;\n\n"
        "pub struct LeafData {\n"
        "    pub tag: i64,\n"
        "}\n\n"
        "fn priv_helper(x: i64) -> i64 {\n"
        "    return x + 10;\n"
        "}\n\n"
        "pub fn compute(x: i64, bonus: i64) -> i64 {\n"
        "    return priv_helper(x) * 2 + bonus;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "sig-edit-broken", 1, expect_trace="warm-closure")

    write_file(
        pkg / "src/mid/mid.kizu",
        "import app::leaf;\n\n"
        "pub struct Item {\n"
        "    pub month: leaf::Month,\n"
        "    pub data: leaf::LeafData,\n"
        "    pub value: i64,\n"
        "}\n\n"
        "pub fn make_item(v: i64) -> Item {\n"
        "    let m: leaf::Month = 6;\n"
        "    return Item { month: m, data: leaf::LeafData { tag: 1 }, value: leaf::compute(v, 5) };\n"
        "}\n",
    )
    write_file(
        pkg / "src/imp_user/imp_user.kizu",
        "import app::nested;\n\n"
        "pub struct WrapLeaf {\n"
        "    pub data: app::leaf::LeafData,\n"
        "}\n\n"
        "pub fn use_implicit(x: i64) -> i64 {\n"
        "    let w = WrapLeaf { data: app::leaf::LeafData { tag: 2 } };\n"
        "    return app::leaf::compute(x, 1) + w.data.tag + nested::top_val() + nested::deep::deep_val(x);\n"
        "}\n",
    )
    write_file(
        pkg / "src/same_line/same_line.kizu",
        "import app::pred_dep;\n"
        "import app::leaf; import app::pred;\n"
        "import app::mid;\n\n"
        "pub fn kept_pair(x: i64) -> i64 { return mid::make_item(x).value; } pub fn kept_second() -> i64 { return 2; }\n\n"
        "pub fn use_both(x: i64) -> i64 {\n"
        "    let ev = pred::make_even();\n"
        "    let ok = if pred_dep::check_even(cast<u64>(ev)) { 1 } else { 0 };\n"
        "    return leaf::compute(x, 1) + cast<i64>(ev) + kept_pair(x) + kept_second() + ok;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "sig-edit-fixed", 0, expect_trace="warm-closure")

    write_file(
        pkg / "src/leaf/leaf.kizu",
        "import app::mid;\n\n"
        "pub type Month = i64 where 1..=12;\n\n"
        "pub struct LeafData {\n"
        "    pub tag: i64,\n"
        "}\n\n"
        "pub fn compute(x: i64, bonus: i64) -> i64 {\n"
        "    let _ = mid::make_item(x);\n"
        "    return x + bonus;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "import-cycle-introduced", 1, expect_trace="cold-fallback")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "import-cycle-removed", 0, expect_trace="warm-closure")

    os.utime(pkg / "src/leaf/leaf.kizu", None)
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "touch-leaf-refresh", 0, expect_trace="warm-noop")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "touch-leaf-post-noop", 0, expect_trace="warm-noop")
    write_file(
        pkg / "src/mid/mid.kizu",
        "import app::leaf;\n\n"
        "pub struct Item {\n"
        "    pub month: leaf::Month,\n"
        "    pub data: leaf::LeafData,\n"
        "    pub value: i64,\n"
        "}\n\n"
        "pub fn make_item(v: i64) -> Item {\n"
        "    let m: leaf::Month = 4;\n"
        "    return Item { month: m, data: leaf::LeafData { tag: 1 }, value: leaf::compute(v) + 2 };\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "touch-leaf-then-edit-mid", 0, expect_trace="warm-closure")

    write_base()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "pre-corrupt-restore", 0, expect_trace="warm-closure")

    for pack_file in list((warm_cache / "mod-v1").glob("*.v1")):
        raw = bytearray(pack_file.read_bytes())
        raw[16] ^= 0xFF
        pack_file.write_bytes(bytes(raw))
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "pack-corrupt-flip-recovery", 0, expect_trace="cold")
    assert_pack_invariants(warm_cache, "pack-corrupt-flip-recovery")

    for pack_file in list((warm_cache / "mod-v1").glob("*.v1")):
        pack_file.write_bytes(pack_file.read_bytes()[:24])
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "pack-corrupt-truncate-recovery", 0, expect_trace="cold")
    assert_pack_invariants(warm_cache, "pack-corrupt-truncate-recovery")

    std_err_caches = list(warm_cache.glob("std-error-codes-*.v1"))
    assert len(std_err_caches) == 1, f"expected 1 std-error-codes cache, got {std_err_caches}"
    std_err_caches[0].write_text("kizu-std-error-codes-v1\ndir /legacy\nfiles 0\nsets 0\nbase 1\n", encoding="utf-8")
    for f in list((warm_cache / "mod-v1").glob("std-iface-*.v1")):
        f.unlink()
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "legacy-std-error-cache-ignored", 0)
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "legacy-std-error-cache-next-warm", 0, expect_trace="warm-noop")

    write_file(warm_cache / "mod-v1/.check-leaked-1-2.tmp", "tmp")
    env = {**os.environ, "KIZU_LIB_DIR": lib_dir, "KIZU_CACHE_DIR": str(warm_cache)}
    pruned = subprocess.run([kizu, "cache", "prune"], env=env, capture_output=True, text=True, timeout=60)
    assert pruned.returncode == 0, f"cache prune failed:\n{pruned.stderr}"
    remaining = list_cache_files(warm_cache)
    for rel in remaining:
        base = os.path.basename(rel)
        assert not base.startswith("std-iface-"), f"cache prune left std-iface: {rel}"
        assert not base.startswith("modir-"), f"cache prune left modir: {rel}"
        assert not base.startswith("check-"), f"cache prune left check: {rel}"
        assert not base.endswith(".tmp"), f"cache prune left tmp: {rel}"
    print("check_incremental_pack: cache-prune-sidecars ok", flush=True)


def exercise_relative_paths(kizu: str, lib_dir: str, tmp: Path) -> None:
    rel_root = tmp / "rel-suite"
    shared = rel_root / "shared"
    pkg = rel_root / "app"
    cache_dot = tmp / "cache-dot"
    cache_toml = tmp / "cache-toml"
    cache_dot.mkdir(parents=True, exist_ok=True)
    cache_toml.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "relapp"\nversion = "0.1.0"\n\n[modules]\npaths = ["src", "../shared"]\n')
    write_file(shared / "sh/sh.kizu", "pub fn shared_fn(x: i64) -> i64 {\n    return x + 10;\n}\n")
    write_file(
        pkg / "src/main.kizu",
        "import relapp::sh;\n\n"
        "pub fn main() -> void {\n"
        "    print(sh::shared_fn(1));\n"
        "    return;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, cache_dot, tmp, ".", "rel-dot-cold", 0, expect_trace="cold", cwd=pkg)
    compare_warm_cold(kizu, lib_dir, cache_dot, tmp, ".", "rel-dot-noop", 0, expect_trace="warm-noop", cwd=pkg)
    write_file(shared / "sh/sh.kizu", "pub fn shared_fn(x: i64) -> i64 {\n    return x + 20;\n}\n")
    compare_warm_cold(kizu, lib_dir, cache_dot, tmp, ".", "rel-dot-shared-edit", 0, expect_trace="warm-closure", cwd=pkg)

    compare_warm_cold(kizu, lib_dir, cache_toml, tmp, "app/kizu.toml", "rel-toml-cold", 0, expect_trace="cold", cwd=rel_root)
    compare_warm_cold(kizu, lib_dir, cache_toml, tmp, "app/kizu.toml", "rel-toml-noop", 0, expect_trace="warm-noop", cwd=rel_root)
    write_file(shared / "sh/sh.kizu", "pub fn shared_fn(x: i64) -> i64 {\n    return x + 30;\n}\n")
    compare_warm_cold(kizu, lib_dir, cache_toml, tmp, "app/kizu.toml", "rel-toml-shared-edit", 0, expect_trace="warm-closure", cwd=rel_root)


def exercise_implicit_root_namespace(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "imp-root-app"
    warm_cache = tmp / "imp-root-cache"
    warm_cache.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "impapp"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')

    def write_imp(helper_sig: str, helper_body: str, sub_body: str):
        write_file(
            pkg / "src/main.kizu",
            "import impapp::sub;\n"
            "import impapp::other;\n\n"
            f"pub fn root_helper({helper_sig}) -> i64 {{\n"
            f"    {helper_body}\n"
            "}\n\n"
            "pub fn main() -> void {\n"
            "    print(sub::call_root(1) + other::val());\n"
            "    return;\n"
            "}\n",
        )
        write_file(
            pkg / "src/sub/sub.kizu",
            "pub fn call_root(x: i64) -> i64 {\n"
            f"    {sub_body}\n"
            "}\n",
        )
        write_file(
            pkg / "src/other/other.kizu",
            "pub fn val() -> i64 {\n"
            "    return 42;\n"
            "}\n",
        )

    write_imp("x: i64", "return x + 1;", "return impapp::root_helper(x);")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "imp-root-cold", 0, expect_trace="cold")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "imp-root-noop", 0, expect_trace="warm-noop")

    write_file(pkg / "src/other/other.kizu", "pub fn val() -> i64 {\n    return 43;\n}\n")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "imp-root-unrelated-edit", 0, expect_trace="warm-closure")

    write_imp("x: i64", "return x + 1;", "return impapp::root_helper(x) + 5;")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "imp-root-sub-edit", 0)

    write_imp("x: i64, y: i64", "return x + y;", "return impapp::root_helper(x) + 5;")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "imp-root-sig-broken", 1)


def exercise_ct_uninstantiated_generic(kizu: str, lib_dir: str, tmp: Path) -> None:
    pkg = tmp / "ct-gen-app"
    warm_cache = tmp / "ct-gen-cache"
    warm_cache.mkdir(parents=True, exist_ok=True)
    write_file(pkg / "kizu.toml", '[package]\nname = "ctgen"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        pkg / "src/ct_src/ct_src.kizu",
        "import std::crypto;\n\n"
        "pub fn make_secret(k: u64) -> u64 {\n"
        "    return crypto::secret<u64>(k);\n"
        "}\n",
    )
    write_file(
        pkg / "src/ct_gen/ct_gen.kizu",
        "import ctgen::ct_src;\n\n"
        "pub fn ping() -> i64 {\n"
        "    return 1;\n"
        "}\n\n"
        "pub fn wrap<T>(x: T) -> u64 {\n"
        "    let _ = x;\n"
        "    return ct_src::make_secret(7);\n"
        "}\n",
    )
    write_file(
        pkg / "src/main.kizu",
        "import ctgen::ct_gen;\n\n"
        "pub fn main() -> void {\n"
        "    print(ct_gen::ping());\n"
        "    return;\n"
        "}\n",
    )
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-gen-cold", 0, expect_trace="cold")
    compare_warm_cold(kizu, lib_dir, warm_cache, tmp, str(pkg), "ct-gen-noop", 0, expect_trace="warm-noop")

    write_file(
        pkg / "src/main.kizu",
        "import ctgen::ct_gen;\n\n"
        "pub fn main() -> void {\n"
        "    if ct_gen::wrap<i64>(1) == 0 {\n"
        "        print(1);\n"
        "    }\n"
        "    return;\n"
        "}\n",
    )
    compare_warm_cold(
        kizu,
        lib_dir,
        warm_cache,
        tmp,
        str(pkg),
        "ct-gen-uninstantiated-leak",
        1,
        "constant-time error",
        expect_trace="warm-closure",
    )


def exercise_shared_cache_std_edit(kizu: str, lib_dir: str, tmp: Path) -> None:
    lib_copy = tmp / "lib-copy"
    shutil.copytree(lib_dir, lib_copy)
    shared_cache = tmp / "shared-std-cache"
    shared_cache.mkdir(parents=True, exist_ok=True)
    pkg_a = tmp / "std-pkg-a"
    pkg_b = tmp / "std-pkg-b"
    write_file(pkg_a / "kizu.toml", '[package]\nname = "pkga"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        pkg_a / "src/main.kizu",
        "import std::rand;\n\n"
        "pub fn main() -> void {\n"
        "    var rng = rand::new(1);\n"
        "    print(rng.next());\n"
        "    return;\n"
        "}\n",
    )
    write_file(pkg_b / "kizu.toml", '[package]\nname = "pkgb"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n')
    write_file(
        pkg_b / "src/main.kizu",
        "pub fn main() -> void {\n"
        "    print(42);\n"
        "    return;\n"
        "}\n",
    )
    lib_copy_str = str(lib_copy)
    compare_warm_cold(kizu, lib_copy_str, shared_cache, tmp, str(pkg_a), "std-shared-pkgA-cold", 0, expect_trace="cold")
    compare_warm_cold(kizu, lib_copy_str, shared_cache, tmp, str(pkg_a), "std-shared-pkgA-noop", 0, expect_trace="warm-noop")

    rand_file = lib_copy / "std/src/rand/rand.kizu"
    orig_rand = rand_file.read_text(encoding="utf-8")
    broken_rand = orig_rand.replace(
        "pub fn new(seed: i64) -> std::rand::Rng {\n    return Rng { state: cast<u64>(seed) };\n}",
        "pub fn new(seed: i64, salt: i64) -> std::rand::Rng {\n    return Rng { state: cast<u64>(seed ^ salt) };\n}",
        1,
    )
    assert broken_rand != orig_rand, "std-shared: failed to patch std::rand::new"
    rand_file.write_text(broken_rand, encoding="utf-8")

    time.sleep(0.08)
    res_b, _ = run_check(kizu, lib_copy_str, shared_cache, str(pkg_b))
    assert res_b.returncode == 0, f"std-shared-pkgB failed:\n{res_b.stderr}"

    compare_warm_cold(kizu, lib_copy_str, shared_cache, tmp, str(pkg_a), "std-shared-pkgA-broken-after-pkgB", 1)


def exercise(kizu: str, lib_dir: str) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="kizu-incr-pack-test-"))
    try:
        exercise_core(kizu, lib_dir, tmp)
        exercise_relative_paths(kizu, lib_dir, tmp)
        exercise_implicit_root_namespace(kizu, lib_dir, tmp)
        exercise_ct_uninstantiated_generic(kizu, lib_dir, tmp)
        exercise_shared_cache_std_edit(kizu, lib_dir, tmp)
        print("check_incremental_pack: ALL PASSED", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: check_incremental_pack.py <kizu-bin>", file=sys.stderr)
        sys.exit(2)
    repo = Path(__file__).resolve().parents[2]
    kizu = str(Path(sys.argv[1]).resolve())
    lib_dir = os.environ.get("KIZU_LIB_DIR") or str(repo / "lib/kizu")
    exercise(kizu, lib_dir)


if __name__ == "__main__":
    main()
