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


def run_check(kizu: str, lib_dir: str, cache_dir: Path, pkg: Path, timeout_s: int = 120):
    env = {**os.environ, "KIZU_LIB_DIR": lib_dir, "KIZU_CACHE_DIR": str(cache_dir)}
    return subprocess.run(
        [kizu, "check", str(pkg)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )


def compare_warm_cold(kizu: str, lib_dir: str, warm_cache: Path, tmp: Path, pkg: Path, label: str, expect_code: int, expect_err: str = ""):
    time.sleep(0.08)
    warm = run_check(kizu, lib_dir, warm_cache, pkg)
    cold_cache = tmp / "cold-cache"
    shutil.rmtree(cold_cache, ignore_errors=True)
    cold_cache.mkdir(parents=True, exist_ok=True)
    for seed in warm_cache.glob("compiler-digest-*.v1"):
        shutil.copy2(seed, cold_cache / seed.name)
    cold = run_check(kizu, lib_dir, cold_cache, pkg)
    assert warm.returncode == cold.returncode, (
        f"{label}: exit mismatch warm={warm.returncode} cold={cold.returncode}\n"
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
    print(f"check_incremental_pack: {label} ok (code={cold.returncode})", flush=True)
    return warm


def assert_pack_invariants(cache_dir: Path, label: str) -> list:
    files = list_cache_files(cache_dir)
    for rel in files:
        base = os.path.basename(rel)
        assert not base.startswith("stub-"), f"{label}: unexpected legacy stub file {rel}"
        assert not base.startswith("std-file-"), f"{label}: unexpected legacy std-file {rel}"
    check_packs = [cache_dir / f for f in files if os.path.basename(f).startswith("check-")]
    std_packs = [cache_dir / f for f in files if os.path.basename(f).startswith("std-iface-")]
    assert len(check_packs) == 1, f"{label}: expected 1 check pack, got {check_packs}"
    assert check_packs[0].read_bytes()[:8] == b"KZCPK001", f"{label}: bad check pack magic"
    if std_packs:
        assert len(std_packs) == 1, f"{label}: expected 1 std pack, got {std_packs}"
        assert std_packs[0].read_bytes()[:8] == b"KZSPK001", f"{label}: bad std pack magic"
    return files


def exercise(kizu: str, lib_dir: str) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="kizu-incr-pack-test-"))
    try:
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
                pkg / "src/main.kizu",
                "import app::ct_caller;\n"
                "import app::leaf;\n"
                "import app::mid;\n"
                "import app::pred;\n\n"
                "pub fn main() -> void {\n"
                "    let item = mid::make_item(3);\n"
                "    let ev: pred::EvenU64 = 2;\n"
                "    let m: leaf::Month = 12;\n"
                "    print(item.value + item.data.tag + cast<i64>(ev) + cast<i64>(m));\n"
                "    print(ct_caller::check_secret(5) + ct_caller::relay(1));\n"
                "    return;\n"
                "}\n",
            )

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "base-cold", 0)
        base_files = assert_pack_invariants(warm_cache, "base-cold")

        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "base-noop", 0)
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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "leaf-body-edit", 0)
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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "mid-body-edit", 0)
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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "type-error", 1)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ownership-error", 1)

        write_file(
            pkg / "src/main.kizu",
            "import app::leaf;\n\n"
            "pub fn main() -> void {\n"
            "    print(leaf::priv_helper(1));\n"
            "    return;\n"
            "}\n",
        )
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "private-fn-access", 1, "private")

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "restored-base", 0)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "where-interval-tightened", 1)

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "where-interval-restored", 0)

        write_file(
            pkg / "src/pred_dep/pred_dep.kizu",
            "pub fn check_even(x: u64) -> bool {\n"
            "    return x % 4 == 0;\n"
            "}\n",
        )
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "where-predicate-cross-module-edit", 1)

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "where-predicate-cross-module-restored", 0)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "transitive-iface-struct-edit", 1)

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "transitive-iface-restored", 0)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ct2-callee-leak", 1, "secret")

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ct2-restored", 0)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ct3-callee-escapes-secret", 1, "secret")

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ct3-restored", 0)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ct1-caller-passes-secret", 1, "secret")

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "ct1-restored", 0)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "sig-edit-broken", 1)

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "sig-edit-fixed", 0)
        assert assert_pack_invariants(warm_cache, "sig-edit-fixed") == base_files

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
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "import-cycle-introduced", 1)

        write_base()
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "import-cycle-removed", 0)

        for pack_file in list((warm_cache / "mod-v1").glob("*.v1")):
            raw = bytearray(pack_file.read_bytes())
            raw[16] ^= 0xFF
            pack_file.write_bytes(bytes(raw))
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "pack-corrupt-flip-recovery", 0)
        assert assert_pack_invariants(warm_cache, "pack-corrupt-flip-recovery") == base_files

        for pack_file in list((warm_cache / "mod-v1").glob("*.v1")):
            pack_file.write_bytes(pack_file.read_bytes()[:24])
        compare_warm_cold(kizu, lib_dir, warm_cache, tmp, pkg, "pack-corrupt-truncate-recovery", 0)
        assert assert_pack_invariants(warm_cache, "pack-corrupt-truncate-recovery") == base_files

        print("check_incremental_pack: ALL PASSED", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: check_incremental_pack.py <kizu-bin>", file=sys.stderr)
        sys.exit(2)
    repo = Path(__file__).resolve().parents[2]
    kizu = sys.argv[1]
    lib_dir = os.environ.get("KIZU_LIB_DIR") or str(repo / "lib/kizu")
    exercise(kizu, lib_dir)


if __name__ == "__main__":
    main()
