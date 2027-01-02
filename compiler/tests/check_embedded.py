from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import threading


def resolve_workers():
    default = max(1, min(os.cpu_count() or 1, 4))
    raw = os.environ.get("KIZU_JOBS", "")
    if raw.isdigit() and int(raw) > 0:
        return max(1, min(int(raw), 4))
    return default


def main(kizu, tmp):
    root = Path(__file__).resolve().parents[2]
    source = root / "examples" / "hello.kizu"
    tour = root / "examples" / "tour" / "basics.kizu"
    embed_ref = Path(sys.argv[2]) if len(sys.argv) > 2 else None

    def make_tree(name):
        tree = tmp / name
        shutil.copytree(root / "compiler" / "runtime", tree / "compiler" / "runtime")
        shutil.copytree(root / "lib" / "kizu" / "std", tree / "lib" / "kizu" / "std")
        return tree, tree / "lib" / "kizu"

    ro_tree, ro_lib = make_tree("tree-ro")
    rt_tree, rt_lib = make_tree("tree-rt")
    std_tree, std_lib = make_tree("tree-std")

    sample_ro = tmp / "sample-ro.kizu"
    sample_ro.write_text('test "sample" { print("ok"); }\n')
    sample_rt = tmp / "sample-rt.kizu"
    sample_rt.write_text('test "sample" { print("ok"); }\n')
    sample_std = tmp / "sample-std.kizu"
    sample_std.write_text('test "sample" { print("ok"); }\n')

    borrow = tmp / "borrow.kizu"
    borrow.write_text("""\
import std::mem;

struct Config {
    limit: mem::Limit,
}

fn (var self: Config) read() -> i64 {
    return mem::limit_bytes(self.limit);
}

fn first(items: []mem::Limit) -> i64 {
    with items[0] |limit| {
        return mem::limit_bytes(limit);
    }
}

fn main() {
    var c = Config { limit: mem::Limit::Bytes(4) };
    var items = [1]mem::Limit{ mem::Limit::Bytes(7) };
    print(c.read() + first(items.as_slice()));
}
""")

    normalize = tmp / "normalize.kizu"
    normalize.write_text("""\
import std::mem;
import std::unicode;
fn main() -> unicode::GrowError!void {
    region r(mem::page_backing()) {
        let s = try unicode::normalize(var r, "e\u0301", unicode::Form::Nfc);
        print(s.as_bytes());
    }
    return;
}
""", encoding="utf-8")

    mixed = tmp / "mixed"
    (mixed / "src").mkdir(parents=True)
    (mixed / "kizu.toml").write_text('[package]\nname = "app"\n')
    (mixed / "src" / "main.kizu").write_text("""\
import std::http;
import std::http::h2;
import std::mem;
fn plain(v: http::Connection) -> bool {
    if v.alpn() |_| { return false; }
    if mem::len(v.peer_cert_der()) > 0 { return false; }
    return v.cipher_suite() == null and v.negotiated_group() == null;
}
fn plain_h2(v: h2::ClientConnection) -> bool {
    if v.alpn() |_| { return false; }
    if mem::len(v.peer_cert_der()) > 0 { return false; }
    return v.cipher_suite() == null and v.negotiated_group() == null;
}
fn main() {
    let first: fn(http::Connection) -> bool = plain;
    let second: fn(h2::ClientConnection) -> bool = plain_h2;
    let _ = first;
    let _ = second;
    print("ok");
}
""")

    seq_lock = threading.Lock()
    sequence = 0

    def next_seq():
        nonlocal sequence
        with seq_lock:
            sequence += 1
            return sequence

    def invoke(*args, lib=None, disabled=False, cache=None, success=True):
        seq = next_seq()
        trace_file = tmp / f"trace-{seq}"
        cache_dir = cache or (tmp / f"cache-{seq}")
        env = dict(
            os.environ,
            KIZU_LIB_DIR=str(lib or ro_lib),
            KIZU_EMBED_TRACE_FILE=str(trace_file),
            KIZU_CACHE_DIR=str(cache_dir),
            KIZU_JOBS="1",
        )
        if "--triple" in args:
            env["MACOSX_DEPLOYMENT_TARGET"] = "17.0"
        env.pop("KIZU_NO_EMBED_CACHE", None)
        if disabled:
            env["KIZU_NO_EMBED_CACHE"] = "1"
        result = subprocess.run([kizu, *args], cwd=tmp, env=env, capture_output=True, timeout=300)
        if (result.returncode == 0) != success:
            raise AssertionError((args, result.returncode, result.stdout, result.stderr))
        log = trace_file.read_text() if trace_file.exists() else ""
        trace_file.unlink(missing_ok=True)
        return result, log

    def hit(*args, lib=None, cache=None):
        result, log = invoke(*args, lib=lib, cache=cache)
        assert "KZESPK01 chunks=" in log and "chunks=0" not in log, (args, log)
        if args[0] != "check":
            assert "KZIRPK01 " in log and "std::fmt" in log, (args, log)
            if args[-1] == source:
                assert "std::unicode" not in log, (args, log)
        if args[0] == "run":
            assert "stitched=0 " not in log, (args, log)
        return result, log

    def miss(*args, **options):
        result, log = invoke(*args, **options)
        assert not log, (args, log)
        return result

    def native(*args, runtime_slot=None, seed=False, **options):
        result, log = invoke(*args, **options)
        slots = [line for line in log.splitlines() if line.startswith("KZRT0001 ")]
        assert slots == ([f"KZRT0001 {runtime_slot}"] if runtime_slot else []), (args, log)
        hits = [int(line.split("=")[1]) for line in log.splitlines() if line.startswith("KZCGPK01 hits=")]
        assert (len(hits) == 1 and hits[0] > 0) if seed else not hits, (args, log)
        return result

    embed_ro_cache = tmp / "cache-embed-ro"
    disabled_cache = tmp / "cache-disabled"
    examples = ["region_fs_process.kizu", "std_json_float.kizu", "http2_loopback.kizu"]
    unit_flags = [[], ["--opt"], ["--opt=size"]]

    def run_std_mutations():
        std = std_lib / "std"
        warm = tmp / "warm-std"
        hit("check", source, lib=std_lib, cache=warm)
        for idx, file in enumerate([std / "src" / "fmt" / "fmt.kizu", std / "src" / "unicode" / "ccc.bin", std / "README.md"]):
            original = file.read_bytes()
            changed = bytearray(original)
            changed[-2] ^= 1
            if file.suffix == ".kizu":
                changed = original.replace(b"    ", b"   \t", 1)
            assert changed != original and len(changed) == len(original)
            stamp = file.stat()
            file.write_bytes(changed)
            os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            miss("check", source, lib=std_lib, cache=warm)
            miss("build", "--target", "native", "-o", tmp / f"changed-std-{idx}", source, lib=std_lib)
            miss("test", sample_std, lib=std_lib)
            file.write_bytes(original)
            hit("check", source, lib=std_lib)
        duration = tmp / "duration.kizu"
        duration.write_text("import std::time;\nfn main() { let second = time::seconds(1); print(second.as_millis()); }\n")
        clock = std / "src" / "time" / "time.kizu"
        original = clock.read_bytes()
        changed = original.replace(b"1000", b"2000", 1)
        stamp = clock.stat()
        assert hit("run", duration, lib=std_lib, cache=warm)[0].stdout.strip() == b"1000"
        clock.write_bytes(changed)
        os.utime(clock, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        assert miss("run", duration, lib=std_lib, cache=warm).stdout.strip() == b"2000"
        assert miss("run", duration, lib=std_lib).stdout.strip() == b"2000"
        clock.write_bytes(original)
        assert hit("run", duration, lib=std_lib)[0].stdout.strip() == b"1000"
        extra = std / "src" / "fmt" / "extra.kizu"
        extra.write_text("pub fn added() -> i64 { return 1; }\n")
        miss("check", source, lib=std_lib)
        added = tmp / "added.kizu"
        added.write_text("import std::fmt;\nfn main() { print(fmt::added()); }\n")
        assert miss("run", added, lib=std_lib).stdout.strip() == b"1"
        extra.unlink()
        other = std / "src" / "fmt" / "new.bin"
        other.write_bytes(b"x")
        miss("check", source, lib=std_lib)
        other.unlink()
        directory = std / "src" / "unicode"
        removed = tmp / "std-removed"
        directory.rename(removed)
        miss("check", source, lib=std_lib)
        removed.rename(directory)
        hit("check", source, lib=std_lib)
        miss("check", added, lib=std_lib, success=False)
        manifest = std / "kizu.toml"
        manifest.unlink()
        failure = miss("check", source, lib=std_lib, success=False)
        assert b"kizu.toml" in failure.stderr

    def run_rt_mutations():
        rt_runtime = rt_tree / "compiler" / "runtime"
        for idx, file in enumerate([rt_runtime / "core.kizu", rt_runtime / "windows.kizu"]):
            original = file.read_bytes()
            stamp = file.stat()
            changed = original.replace(b"    ", b"   \t", 1)
            assert changed != original
            file.write_bytes(changed)
            os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            pair_cache = tmp / f"cache-rt-changed-{idx}"
            native("run", source, lib=rt_lib, cache=pair_cache)
            native("run", "--opt", source, lib=rt_lib, cache=pair_cache)
            native("test", sample_rt, lib=rt_lib)
            file.write_bytes(original)
            native("run", source, lib=rt_lib, runtime_slot="none", seed=True)
        added_runtime = rt_runtime / "added.kizu"
        added_runtime.write_bytes(b"\n")
        native("run", source, lib=rt_lib)
        added_runtime.unlink()
        moved_core = tmp / "rt-core.kizu"
        (rt_runtime / "core.kizu").rename(moved_core)
        native("run", source, lib=rt_lib)
        moved_core.rename(rt_runtime / "core.kizu")

    def run_regen():
        regen = tmp / "regen"
        miss("cache", "embed-gen", "--lib-dir", ro_lib, "--out", regen)
        for name, magic, limit in [
            ("std_pack.bin", b"KZESPK01", 320),
            ("std_ir_host.bin", b"KZIRPK01", 550),
            ("runtime_host.bin", b"KZRT0001", 110),
            ("cg_seed_host.bin", b"KZCGPK01", 144),
        ]:
            data = (regen / name).read_bytes()
            assert data.startswith(magic) and len(data) <= limit * 1024
            assert data == (embed_ref / name).read_bytes(), name
        runtime_pack = (regen / "runtime_host.bin").read_bytes()
        assert struct.unpack_from("<I", runtime_pack, 12)[0] == 2
        table = struct.unpack_from("<Q", runtime_pack, 40)[0]
        for slot, flags in enumerate([[], ["--opt"]]):
            off, size, raw_size = struct.unpack_from("<QQQ", runtime_pack, table + 24 * slot)
            blob = subprocess.check_output(["zstd", "-qdc"], input=runtime_pack[off:off + size])
            assert len(blob) == raw_size
            cache = tmp / f"runtime-{slot}"
            out_app = tmp / f"app-runtime-{slot}"
            args = ["build", "--target", "native", *flags, "-o", out_app, source]
            native(*args, cache=cache, runtime_slot=("none", "speed")[slot], seed=not slot)
            assert any(path.read_bytes() == blob for path in cache.glob("*.out")), flags
            assert "KZRT0001" not in invoke(*args, cache=cache)[1]
            changed_source = tmp / f"changed-regen-{slot}.kizu"
            changed_source.write_text('fn main() { print("changed"); }\n')
            native(*args[:-1], changed_source, cache=cache, seed=not slot)
            cold = tmp / f"plain-{slot}"
            out_plain = tmp / f"app-plain-{slot}"
            plain_args = ["build", "--target", "native", *flags, "-o", out_plain, source]
            miss(*plain_args, cache=cold, disabled=True)
            assert any(path.read_bytes() == blob for path in cold.glob("*.out")), flags
            if slot == 0:
                shards = [path.read_bytes().split(b"\n", 3)[2] for path in cache.glob("cg-v1/*/*.v1")]
                assert shards and b"std::fmt" not in shards, shards

    def run_minimal():
        mini = tmp / "minimal" / "std"
        sync = mini / "src" / "sync"
        sync.mkdir(parents=True)
        shutil.copyfile(ro_lib / "std" / "kizu.toml", mini / "kizu.toml")
        (sync / "atomic.kizu").write_text(
            'pub error Error { Invalid, }\n'
            'pub extern "atomic" fn spin_loop_hint() -> void\n'
            'pub fn value() -> i64 { return 3; }\n'
        )
        mini_packs = tmp / "minimal-packs"
        mini_cache = tmp / "cache-minimal"
        miss("cache", "embed-gen", "--lib-dir", mini.parent, "--out", mini_packs, cache=mini_cache)
        for name in ["runtime_host.bin", "cg_seed_host.bin"]:
            assert (mini_packs / name).read_bytes() == b"", name
        (sync / "atomic.kizu").write_text(
            'pub fn value() -> i64 { return false; }\n'
            'test "unrelated" {}\n'
        )
        failure = miss("cache", "embed-gen", "--lib-dir", mini.parent, "--out", tmp / "invalid", cache=mini_cache, success=False)
        assert b"type error" in failure.stderr, failure.stderr

    def run_disabled_group():
        out = {}
        out["ir_source"] = miss("ir", source, cache=disabled_cache, disabled=True).stdout
        miss("run", source, cache=disabled_cache, disabled=True)
        miss("test", sample_ro, cache=disabled_cache, disabled=True)
        units = []
        for idx, flags in enumerate(unit_flags):
            unit_path = tmp / f"unit-miss-{idx}.o"
            miss("build", "--target", "native", *flags, "--emit", "unit-obj", "-o", unit_path, source, cache=disabled_cache, disabled=True)
            units.append(unit_path.read_bytes())
        out["units"] = units
        out["examples"] = {
            example: miss("ir", root / "examples" / example, cache=disabled_cache, disabled=True).stdout
            for example in examples
        }
        out["ir_borrow"] = miss("ir", borrow, cache=disabled_cache, disabled=True).stdout
        out["ir_normalize"] = miss("ir", normalize, cache=disabled_cache, disabled=True).stdout
        out["ir_mixed"] = miss("ir", mixed, cache=disabled_cache, disabled=True).stdout
        return out

    def run_embed_ro_group():
        out = {}
        hit("check", source, cache=embed_ro_cache)
        hit("check", "--cpu", "baseline", source, cache=embed_ro_cache)
        units = []
        for idx, flags in enumerate(unit_flags):
            unit_path = tmp / f"unit-hit-{idx}.o"
            hit("build", "--target", "native", *flags, "--emit", "unit-obj", "-o", unit_path, source, cache=embed_ro_cache)
            units.append(unit_path.read_bytes())
        out["units"] = units
        out["ir_source"] = hit("ir", source, cache=embed_ro_cache)[0].stdout
        ex = {}
        for example in examples:
            res, log = hit("ir", root / "examples" / example, cache=embed_ro_cache)
            assert "stitched=0 " not in log, (example, log)
            ex[example] = res.stdout
        out["examples"] = ex
        out["ir_borrow"] = hit("ir", borrow, cache=embed_ro_cache)[0].stdout
        assert hit("run", borrow, cache=embed_ro_cache)[0].stdout.strip() == b"11"
        out["ir_normalize"] = hit("ir", normalize, cache=embed_ro_cache)[0].stdout
        res, log = hit("run", normalize, cache=embed_ro_cache)
        assert res.stdout.strip() == "\u00e9".encode()
        assert "std::unicode" in log, log
        out["ir_mixed_1"] = hit("ir", mixed, cache=embed_ro_cache)[0].stdout
        out["ir_mixed_2"] = hit("ir", mixed, cache=embed_ro_cache)[0].stdout
        return out

    def run_native_pairs():
        miss("check", "--lib-dir", tmp / "missing", source, success=False)
        run_pair = tmp / "cache-run-pair"
        native("run", source, runtime_slot="none", seed=True, cache=run_pair)
        native("run", "--opt", source, runtime_slot="speed", cache=run_pair)
        test_pair = tmp / "cache-test-pair"
        native("test", sample_ro, runtime_slot="none", seed=True, cache=test_pair)
        native("test", "--opt=speed", sample_ro, runtime_slot="speed", cache=test_pair)
        native("run", "--cpu", "baseline", tour, runtime_slot="none", seed=True, cache=tmp / "cache-tour")

    def run_opt_size_pair():
        cache = tmp / "cache-opt-size"
        native("run", "--opt=size", source, cache=cache)
        native("test", "--opt=size", sample_ro, cache=cache)

    def run_debug_pair():
        cache = tmp / "cache-debug"
        native("run", "-g", source, cache=cache)
        native("test", "-g", sample_ro, cache=cache)
        miss("build", "--target", "native", "-g", "--emit", "unit-obj", "-o", tmp / "debug.o", source, cache=cache)

    def run_cpu_native_pair():
        cache = tmp / "cache-cpu-native"
        _, test_log = invoke("test", "--cpu", "native", sample_ro, cache=cache)
        assert [line for line in test_log.splitlines() if line.startswith("KZRT0001 ")] == ["KZRT0001 none"], test_log
        _, opt_log = hit("build", "--target", "native", "--opt", "--cpu", "native", "-o", tmp / "local-opt", source, cache=cache)
        assert [line for line in opt_log.splitlines() if line.startswith("KZRT0001 ")] == ["KZRT0001 speed"], opt_log
        assert not [line for line in opt_log.splitlines() if line.startswith("KZCGPK01 ")], opt_log
        unit_hit = tmp / "local-native-hit.o"
        unit_miss = tmp / "local-native-miss.o"
        hit("build", "--target", "native", "--opt", "--cpu", "native", "--emit", "unit-obj", "-o", unit_hit, source, cache=cache)
        miss("build", "--target", "native", "--opt", "--cpu", "native", "--emit", "unit-obj", "-o", unit_miss, source, cache=tmp / "cache-cpu-native-disabled", disabled=True)
        assert unit_hit.read_bytes() == unit_miss.read_bytes()

    def run_wasm_pair():
        cache = tmp / "cache-wasm"
        miss("check", "--target", "wasm32-wasi", source, cache=cache)
        miss("build", "--target", "wasm32-wasi", "--emit", "wasm", "-o", tmp / "app.wasm", source, cache=cache)

    def run_cpu_pair():
        cache = tmp / "cache-cpu"
        disabled_cpu_cache = tmp / "cache-cpu-disabled"
        cpu = "aarch64-dotprod" if platform.machine().lower() in {"arm64", "aarch64"} else "x86-64-v3"
        hit("check", "--cpu", cpu, source, cache=cache)
        _, none_log = hit("build", "--target", "native", "--cpu", cpu, "-o", tmp / "cpu", source, cache=cache)
        assert [line for line in none_log.splitlines() if line.startswith("KZRT0001 ")] == ["KZRT0001 none"], none_log
        assert not [line for line in none_log.splitlines() if line.startswith("KZCGPK01 ")], none_log
        _, speed_log = hit("build", "--target", "native", "--opt", "--cpu", cpu, "-o", tmp / "cpu-opt", source, cache=cache)
        assert [line for line in speed_log.splitlines() if line.startswith("KZRT0001 ")] == ["KZRT0001 speed"], speed_log
        assert not [line for line in speed_log.splitlines() if line.startswith("KZCGPK01 ")], speed_log
        for idx, flags in enumerate([[], ["--opt"]]):
            u_hit = tmp / f"cpu-unit-hit-{idx}.o"
            u_miss = tmp / f"cpu-unit-miss-{idx}.o"
            hit("build", "--target", "native", "--cpu", cpu, *flags, "--emit", "unit-obj", "-o", u_hit, source, cache=cache)
            miss("build", "--target", "native", "--cpu", cpu, *flags, "--emit", "unit-obj", "-o", u_miss, source, cache=disabled_cpu_cache, disabled=True)
            assert u_hit.read_bytes() == u_miss.read_bytes(), (cpu, flags)
        ir_hit = hit("ir", "--cpu", cpu, source, cache=cache)[0].stdout
        ir_miss = miss("ir", "--cpu", cpu, source, cache=disabled_cpu_cache, disabled=True).stdout
        assert ir_hit == ir_miss, cpu

    def run_cross_group():
        cache = tmp / "cache-cross"
        for idx, triple in enumerate([
            "x86_64-unknown-linux-musl",
            "aarch64-unknown-linux-musl",
            "arm64-apple-ios17.0",
            "x86_64-w64-mingw32",
        ]):
            miss("build", "--target", "native", "--triple", triple, "--emit", "unit-obj", "-o", tmp / f"cross-{idx}.o", source, cache=cache)

    workers = resolve_workers()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(run_std_mutations),
            pool.submit(run_rt_mutations),
        ]
        if embed_ref is not None:
            futures.append(pool.submit(run_regen))
            futures.append(pool.submit(run_minimal))
        disabled_fut = pool.submit(run_disabled_group)
        embed_ro_fut = pool.submit(run_embed_ro_group)
        futures.extend([
            pool.submit(run_native_pairs),
            pool.submit(run_opt_size_pair),
            pool.submit(run_debug_pair),
            pool.submit(run_cpu_native_pair),
            pool.submit(run_wasm_pair),
            pool.submit(run_cpu_pair),
            pool.submit(run_cross_group),
        ])
        for fut in futures:
            fut.result()
        disabled_out = disabled_fut.result()
        embed_ro_out = embed_ro_fut.result()

    for idx, flags in enumerate(unit_flags):
        assert embed_ro_out["units"][idx] == disabled_out["units"][idx], flags
    assert embed_ro_out["ir_source"] == disabled_out["ir_source"]
    for example in examples:
        assert embed_ro_out["examples"][example] == disabled_out["examples"][example], example
    assert embed_ro_out["ir_borrow"] == disabled_out["ir_borrow"]
    assert embed_ro_out["ir_normalize"] == disabled_out["ir_normalize"]
    assert embed_ro_out["ir_mixed_1"] == disabled_out["ir_mixed"]
    assert embed_ro_out["ir_mixed_2"] == disabled_out["ir_mixed"]
    print("embedded caches: std, IR, runtime, codegen, source hashes and target fallback ok")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="kizu-embedded-") as work:
        main(Path(sys.argv[1]).resolve(), Path(work))
