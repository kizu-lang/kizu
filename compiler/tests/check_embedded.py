import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tempfile


def main(kizu, tmp):
    root = Path(__file__).resolve().parents[2]
    source = root / "examples" / "hello.kizu"
    lib = tmp / "lib" / "kizu"
    runtime = tmp / "compiler" / "runtime"
    shutil.copytree(root / "compiler" / "runtime", runtime)
    std = lib / "std"
    shutil.copytree(root / "lib" / "kizu" / "std", std)
    trace = tmp / "trace"
    sequence = 0

    def invoke(*args, disabled=False, cache=None, success=True):
        nonlocal sequence
        sequence += 1
        trace.unlink(missing_ok=True)
        env = dict(os.environ, KIZU_LIB_DIR=str(lib), KIZU_EMBED_TRACE_FILE=str(trace),
                   KIZU_CACHE_DIR=str(cache or tmp / f"cache-{sequence}"))
        if "--triple" in args:
            env["MACOSX_DEPLOYMENT_TARGET"] = "17.0"
        env.pop("KIZU_NO_EMBED_CACHE", None)
        if disabled:
            env["KIZU_NO_EMBED_CACHE"] = "1"
        result = subprocess.run([kizu, *args], cwd=tmp, env=env, capture_output=True, timeout=300)
        if (result.returncode == 0) != success:
            raise AssertionError((args, result.returncode, result.stdout, result.stderr))
        return result, trace.read_text() if trace.exists() else ""

    def hit(*args, cache=None):
        result, log = invoke(*args, cache=cache)
        assert "KZESPK01 chunks=" in log and "chunks=0" not in log, (args, log)
        if args[0] != "check":
            assert "KZIRPK01 " in log and "std::fmt" in log, (args, log)
            if args[-1] == source:
                assert "std::unicode" not in log, (args, log)
        if args[0] == "run":
            assert "stitched=0 " not in log, (args, log)
        return result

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

    if len(sys.argv) > 2:
        regen = tmp / "regen"
        miss("cache", "embed-gen", "--lib-dir", lib, "--out", regen)
        for name, magic, limit in [
            ("std_pack.bin", b"KZESPK01", 320),
            ("std_ir_host.bin", b"KZIRPK01", 550),
            ("runtime_host.bin", b"KZRT0001", 110),
            ("cg_seed_host.bin", b"KZCGPK01", 144),
        ]:
            data = (regen / name).read_bytes()
            assert data.startswith(magic) and len(data) <= limit * 1024
            assert data == (Path(sys.argv[2]) / name).read_bytes(), name
        runtime_pack = (regen / "runtime_host.bin").read_bytes()
        assert struct.unpack_from("<I", runtime_pack, 12)[0] == 2
        table = struct.unpack_from("<Q", runtime_pack, 40)[0]
        for slot, flags in enumerate([[], ["--opt"]]):
            off, size, raw_size = struct.unpack_from("<QQQ", runtime_pack, table + 24 * slot)
            blob = subprocess.check_output(["zstd", "-qdc"], input=runtime_pack[off:off + size])
            assert len(blob) == raw_size
            cache = tmp / f"runtime-{slot}"
            args = ["build", "--target", "native", *flags, "-o", "app", source]
            native(*args, cache=cache, runtime_slot=("none", "speed")[slot], seed=not slot)
            assert any(path.read_bytes() == blob for path in cache.glob("*.out")), flags
            assert "KZRT0001" not in invoke(*args, cache=cache)[1]
            changed_source = tmp / "changed.kizu"
            changed_source.write_text('fn main() { print("changed"); }\n')
            native(*args[:-1], changed_source, cache=cache, seed=not slot)
            cold = tmp / f"plain-{slot}"
            miss(*args, cache=cold, disabled=True)
            assert any(path.read_bytes() == blob for path in cold.glob("*.out")), flags
            if slot == 0:
                shards = [path.read_bytes().split(b"\n", 3)[2] for path in cache.glob("cg-v1/*/*.v1")]
                assert shards and b"std::fmt" not in shards, shards
        mini = tmp / "minimal" / "std"
        sync = mini / "src" / "sync"
        sync.mkdir(parents=True)
        shutil.copyfile(std / "kizu.toml", mini / "kizu.toml")
        (sync / "atomic.kizu").write_text(
            'pub error Error { Invalid, }\n'
            'pub extern "atomic" fn spin_loop_hint() -> void\n'
            'pub fn value() -> i64 { return 3; }\n'
        )
        mini_packs = tmp / "minimal-packs"
        miss("cache", "embed-gen", "--lib-dir", mini.parent, "--out", mini_packs)
        for name in ["runtime_host.bin", "cg_seed_host.bin"]:
            assert (mini_packs / name).read_bytes() == b"", name
        (sync / "atomic.kizu").write_text(
            'pub fn value() -> i64 { return false; }\n'
            'test "unrelated" {}\n'
        )
        failure = miss("cache", "embed-gen", "--lib-dir", mini.parent, "--out", tmp / "invalid", success=False)
        assert b"type error" in failure.stderr, failure.stderr
    miss("check", "--lib-dir", tmp / "missing", source, success=False)
    native("run", source, runtime_slot="none", seed=True)
    native("run", "--opt", source, runtime_slot="speed")
    native("run", "--opt=size", source)
    native("run", "-g", source)
    miss("run", source, disabled=True)
    sample = tmp / "sample.kizu"
    sample.write_text('test "sample" { print("ok"); }\n')
    native("test", sample, runtime_slot="none", seed=True)
    native("test", "--opt=speed", sample, runtime_slot="speed")
    native("test", "--opt=size", sample)
    native("test", "-g", sample)
    native("test", "--cpu", "native", sample)
    miss("test", sample, disabled=True)
    tour = root / "examples" / "tour" / "basics.kizu"
    native("run", "--cpu", "baseline", tour, runtime_slot="none", seed=True)
    for file in [runtime / "core.kizu", runtime / "windows.kizu"]:
        original = file.read_bytes()
        stamp = file.stat()
        changed = original.replace(b"    ", b"   \t", 1)
        assert changed != original
        file.write_bytes(changed)
        os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        native("run", source)
        native("run", "--opt", source)
        native("test", sample)
        file.write_bytes(original)
        native("run", source, runtime_slot="none", seed=True)
    added_runtime = runtime / "added.kizu"
    added_runtime.write_bytes(b"\n")
    native("run", source)
    added_runtime.unlink()
    (runtime / "core.kizu").rename(tmp / "core.kizu")
    native("run", source)
    (tmp / "core.kizu").rename(runtime / "core.kizu")
    warm = tmp / "warm"
    hit("check", source, cache=warm)
    hit("check", "--cpu", "baseline", source)
    for flags in [[], ["--opt"], ["--opt=size"]]:
        build = ["build", "--target", "native", *flags, "--emit", "unit-obj", "-o", "unit.o", source]
        hit(*build)
        unit = (tmp / "unit.o").read_bytes()
        miss(*build, disabled=True)
        assert unit == (tmp / "unit.o").read_bytes(), flags
    assert hit("ir", source).stdout == miss("ir", source, disabled=True).stdout
    for example in ["region_fs_process.kizu", "std_json_float.kizu", "http2_loopback.kizu"]:
        path = root / "examples" / example
        baseline = miss("ir", path, disabled=True).stdout
        assert hit("ir", path).stdout == baseline, example
        assert "stitched=0 " not in trace.read_text(), example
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
    full = miss("ir", borrow, disabled=True).stdout
    assert hit("ir", borrow).stdout == full
    assert hit("run", borrow).stdout.strip() == b"11"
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
    assert hit("ir", normalize).stdout == miss("ir", normalize, disabled=True).stdout
    assert hit("run", normalize).stdout.strip() == "\u00e9".encode()
    assert "std::unicode" in trace.read_text()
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
    cold_ir = miss("ir", mixed, disabled=True).stdout
    assert hit("ir", mixed, cache=warm).stdout == cold_ir
    assert hit("ir", mixed, cache=warm).stdout == cold_ir
    miss("build", "--target", "native", "-g", "--emit", "unit-obj", "-o", "debug.o", source)
    miss("check", "--target", "wasm32-wasi", source)
    miss("build", "--target", "wasm32-wasi", "--emit", "wasm", "-o", "app.wasm", source)
    cpu = "aarch64-dotprod" if platform.machine().lower() in {"arm64", "aarch64"} else "x86-64-v3"
    miss("check", "--cpu", cpu, source)
    miss("build", "--target", "native", "--cpu", cpu, "-o", "cpu", source)
    miss("build", "--target", "native", "--cpu", "native", "-o", "local", source)
    for triple in ["x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl",
                   "arm64-apple-ios17.0", "x86_64-w64-mingw32"]:
        miss("build", "--target", "native", "--triple", triple, "--emit", "unit-obj", "-o", "cross.o", source)
    for file in [std / "src" / "fmt" / "fmt.kizu", std / "src" / "unicode" / "ccc.bin", std / "README.md"]:
        original = file.read_bytes()
        changed = bytearray(original)
        changed[-2] ^= 1
        if file.suffix == ".kizu":
            changed = original.replace(b"    ", b"   \t", 1)
        assert changed != original and len(changed) == len(original)
        stamp = file.stat()
        file.write_bytes(changed)
        os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        miss("check", source, cache=warm)
        miss("build", "--target", "native", "-o", "changed", source)
        miss("test", sample)
        file.write_bytes(original)
        hit("check", source)
    duration = tmp / "duration.kizu"
    duration.write_text("import std::time;\nfn main() { let second = time::seconds(1); print(second.as_millis()); }\n")
    clock = std / "src" / "time" / "time.kizu"
    original = clock.read_bytes()
    changed = original.replace(b"1000", b"2000", 1)
    stamp = clock.stat()
    assert hit("run", duration, cache=warm).stdout.strip() == b"1000"
    clock.write_bytes(changed)
    os.utime(clock, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert miss("run", duration, cache=warm).stdout.strip() == b"2000"
    assert miss("run", duration).stdout.strip() == b"2000"
    clock.write_bytes(original)
    assert hit("run", duration).stdout.strip() == b"1000"
    extra = std / "src" / "fmt" / "extra.kizu"
    extra.write_text("pub fn added() -> i64 { return 1; }\n")
    miss("check", source)
    added = tmp / "added.kizu"
    added.write_text("import std::fmt;\nfn main() { print(fmt::added()); }\n")
    assert miss("run", added).stdout.strip() == b"1"
    extra.unlink()
    other = std / "src" / "fmt" / "new.bin"
    other.write_bytes(b"x")
    miss("check", source)
    other.unlink()
    directory = std / "src" / "unicode"
    directory.rename(tmp / "removed")
    miss("check", source)
    (tmp / "removed").rename(directory)
    hit("check", source)
    miss("check", added, success=False)
    manifest = std / "kizu.toml"
    manifest.unlink()
    failure = miss("check", source, success=False)
    assert b"kizu.toml" in failure.stderr
    print("embedded caches: std, IR, runtime, codegen, source hashes and target fallback ok")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="kizu-embedded-") as work:
        main(Path(sys.argv[1]).resolve(), Path(work))
