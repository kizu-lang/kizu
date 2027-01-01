import json
import os
from pathlib import Path
import platform
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time


def exercise_gpu_convergence(invoke, root):
    kernel = root / "convergence.kizu"
    prelude = (
        'import std::gpu;\n'
        'fn sync() -> void { gpu::barrier(); return; }\n'
        'fn sync_if(flag: bool) -> void { if flag { sync(); } return; }\n'
        'fn positive(i: i64) -> bool { return i > 0; }\n'
        'fn stall() -> void { while true {} return; }\n'
        'fn spin(flag: bool) -> void { while flag {} return; }\n'
        'fn descend(i: i64) -> void { if i > 0 { descend(i - 1); } return; }\n'
        'fn early(i: i64) -> bool { if i == 0 { return true; } return false; }\n'
        'fn scan(v: u32) -> u32 { return gpu::simd_prefix_exclusive_sum_u32(v); }\n'
        '@workgroup_size(64)\n'
        'export "gpu" fn run(src: []u32, var out: []u32, n: i64) -> void {\n'
        '    let i = gpu::local_index(); let _ = i;\n'
    )
    barrier = "workgroup barrier requires workgroup-uniform control flow"
    collective = "SIMD collective requires subgroup-uniform control flow"
    cases = (
        ("if i > 0 { gpu::barrier(); }", barrier),
        ("if i > 0 { return; } sync();", barrier),
        ("if gpu::simdgroup_index() == 0 { sync(); }", barrier),
        ("for 0..i |_| { sync(); }", barrier),
        ("for 0..n |j| { sync(); if j == i { break; } }", barrier),
        ("for 0..n |j| { if j == i { continue; } sync(); }", barrier),
        ("sync_if(positive(i));", barrier),
        ("sync_if(early(i));", barrier),
        ("if i == 0 { stall(); } sync();", "cannot prove convergence"),
        ("spin(i == 0); sync();", "cannot prove convergence"),
        ("descend(i); sync();", "cannot prove convergence"),
        ("while i > 0 {} sync();", "cannot prove convergence"),
        ("while true { if i == 0 { break; } } sync();", "cannot prove convergence"),
        ("if i == 0 { while true {} } out[i] = scan(1);", "cannot prove convergence"),
        ("let x: i32 = 7; out[i] = gpu::simd_prefix_exclusive_sum_u32(x);", "expects u32, got i32"),
        ("let x = if i == 0 { 1 } else { 2 }; sync_if(x == 1);", barrier),
        ("if src[0] > 0 { sync(); }", barrier),
        ("if gpu::lane_index() == 0 { out[i] = scan(1); }", collective),
        ("if i > 0 { return; } out[i] = gpu::simd_sum_u32(src[i]);", collective),
        ("for 0..i |_| { let _ = gpu::simd_shuffle(1.0, 0); }", collective),
        ("for 0..n |j| { if i == j { continue; } out[i] = scan(1); }", collective),
        ("for 0..n |j| { if i == j { return; } } sync();", barrier),
        ("if scan(src[i]) == 0 { sync(); }", barrier),
    )
    for body, error in cases:
        kernel.write_text(prelude + body + "\nreturn;\n}\n", encoding="utf-8")
        invoke("check", kernel, error=error)
        invoke("build", "--target", "metal", "--opt", "--gpu-unchecked", kernel, error=error)
    kernel.write_text(
        'import std::gpu;\n'
        '@workgroup_size(64)\n'
        'export "gpu" fn run(src: []u8, var out: []u8) -> void {\n'
        '    gpu::store_u32x4_u8(var out, 0, gpu::ldmatrix_m8n8_x4_b16(src, 0));\n'
        '    return;\n}\n',
        encoding="utf-8",
    )
    invoke("build", "--target", "ptx", "--opt", "--gpu-unchecked", kernel,
           error="ldmatrix source must be shared memory")
    kernel.write_text(
        "import std::mem;\n" + prelude +
        "if mem::count<u32>(out) > 0 { sync(); }\n"
        "for 0..n |k| { if i == k { break; } } sync();\n"
        "var j = 0; while j < i { j = j + 1; } sync();\n"
        "var step = 0; while true { if step >= i { break; } step = step + 1; } sync();\n"
        "sync_if(positive(n));\n"
        "if gpu::simdgroup_index() == 0 { out[i] = scan(src[i]); }\n"
        "if gpu::simd_sum_u32(src[i]) > 0 { out[i] = scan(1); }\n"
        "return;\n}\n",
        encoding="utf-8",
    )
    for target in ("metal", "spirv", "ptx"):
        for flags in ((), ("--opt", "--gpu-unchecked")):
            invoke("build", "--target", target, *flags, "-o", root / ("output." + target), kernel)


def exercise_gpu_storage(invoke, root):
    source = root / "storage.kizu"
    entry = 'export "gpu" fn run(cells: []sync::AtomicU32) -> void {\n'
    relaxed = "GPU atomics require Ordering::Relaxed"
    mixed = "GPU phi cannot mix address spaces"
    cases = (
        ("let _ = cells[0].load(sync::Ordering::Acquire);", relaxed),
        ("cells[0].store(1, sync::Ordering::Release);", relaxed),
        ("let _ = cells[0].fetch_add(1, sync::Ordering::AcqRel);", relaxed),
        ("let _ = cells[0].fetch_add(1, sync::Ordering::SeqCst);", relaxed),
        ("let _ = cells[0].fetch_sub(1, sync::Ordering::Relaxed);", "only load, store and fetch_add"),
        ("let order = sync::Ordering::Acquire; if gpu::local_index() == 0 { let _ = cells[0].load(order); }", relaxed),
        ("let x = cells[0]; let _ = x;", "cannot copy an indexed atomic cell"),
        ("let a = gpu::group_scratch<sync::AtomicU32>(); a[0] = sync::atomic_u32(1);",
         "ordinary access to GPU atomic storage"),
        ("var a = gpu::group_array<[4]sync::AtomicU32>(); a[0] = sync::atomic_u32(1);",
         "ordinary access to GPU atomic storage"),
        ("var a = gpu::group_array<[4]sync::AtomicI32>(); let x = a[0]; let _ = x;",
         "cannot copy an indexed atomic cell"),
        ("var a = gpu::group_array<[4]sync::AtomicI32>(); a[4].store(1, sync::Ordering::Relaxed);",
         "index 4 is outside"),
        ("let x = sync::atomic_u32(0); let _ = x.fetch_add(1, sync::Ordering::Relaxed);",
         "require a device or workgroup atomic cell"),
        ("let _ = gpu::group_scratch<sync::AtomicU64>();", "group_scratch element must be"),
        ("let a = gpu::group_scratch<u32>(); let b = gpu::group_scratch<i32>(); a[0] = cast<u32>(b[0]);",
         "only one group_scratch allocation"),
        ("let a = gpu::group_scratch<sync::AtomicU32>();"
         "let c = if gpu::local_index() == 0 { a } else { cells };"
         "let _ = c[0].fetch_add(1, sync::Ordering::Relaxed);", mixed),
        ("if cells[0].load(sync::Ordering::Relaxed) == 0 { gpu::barrier(); }",
         "workgroup barrier requires workgroup-uniform control flow"),
    )

    def reject(code, error):
        imports = "import std::sync;\n" if "sync::" in code else ""
        if "gpu::" in code:
            imports += "import std::gpu;\n"
        source.write_text(imports + code, encoding="utf-8")
        invoke("check", source, error=error)
        invoke("build", "--target", "metal", "--opt", "--gpu-unchecked", source, error=error)

    for body, error in cases:
        reject(entry + body + "\nreturn;\n}\n", error)
    reject('export "gpu" fn run(cells: []sync::AtomicI64) { let _ = cells; }\n', "a gpu export takes")
    reject("fn escape() -> []u32 { return gpu::group_scratch<u32>(); }\n",
           "group_scratch requires a GPU entry point")
    reject("fn alias(a: []sync::AtomicU32) -> []sync::AtomicU32 { return a; }\n"
           + entry + "let a = gpu::group_scratch<sync::AtomicU32>(); let _ = alias(a); return; }\n",
           "GPU storage may not escape")
    reject("fn add(a: []sync::AtomicU32) { let _ = a[0].fetch_add(1, sync::Ordering::SeqCst); }\n"
           + entry + "add(cells); return; }\n", relaxed)
    reject("fn add(a: []sync::AtomicU32) { let _ = a[0].fetch_add(1, sync::Ordering::Relaxed); }\n"
           + entry + "var private = [1]sync::AtomicU32{sync::atomic_u32(0)}; add(private.as_slice()); return; }\n",
           "require device or workgroup atomic storage")
    reject("fn select(a: []sync::AtomicU32, b: []sync::AtomicU32, lane: i64) {\n"
           "    let view = if lane == 0 { a } else { b };\n"
           "    let _ = view[0].fetch_add(1, sync::Ordering::Relaxed);\n}\n"
           + entry + "select(cells, gpu::group_scratch<sync::AtomicU32>(), gpu::local_index()); return; }\n", mixed)
    roots = (
        "import std::gpu;\nimport std::sync;\n"
        'export "gpu" fn choose(var out: []u32) -> void {\n'
        "    var fixed = gpu::group_array<[64]sync::AtomicU32>();\n"
        "    let a = fixed.as_slice();\n"
        "    let b = gpu::group_scratch<sync::AtomicU32>();\n"
        "    let view = if gpu::local_index() == 0 { a } else { b };\n"
        "    out[0] = view[0].load(sync::Ordering::Relaxed);\n"
        "    return;\n}\n"
    )
    source.write_text(roots, encoding="utf-8")
    invoke("build", "--target", "spirv", "-o", root / "views.spirv", source,
           error="cannot select between distinct local arrays")
    source.write_text(roots.replace("gpu::group_scratch<sync::AtomicU32>()", "a[1..64]"), encoding="utf-8")
    invoke("build", "--target", "spirv", "-o", root / "views.spirv", source)
    fixture = Path(__file__).resolve().parents[2] / "tests/behavior/fixtures/gpu/atomic_storage.kizu"
    for target in ("metal", "spirv", "ptx"):
        for flags in ((), ("--opt", "--gpu-unchecked")):
            invoke("build", "--target", target, *flags, "-o", root / ("storage." + target), fixture)


def exercise_gpu_data_math(invoke, root):
    source = root / "gpu_data_math_neg.kizu"
    reject_exports = (
        ('unsafe struct BadPtr { p: ptr<f32>, }\nexport "gpu" fn k(xs: []BadPtr) { let _ = xs; }\n', "a gpu export takes"),
        ('struct BadSlice { s: []f32, }\nexport "gpu" fn k(xs: []BadSlice) { let _ = xs; }\n', "a gpu export takes"),
        ('resource struct BadRes { x: i32, }\nexport "gpu" fn k(xs: []BadRes) { let _ = xs; }\n', "a gpu export takes"),
        ('union BadUnion { A(i32), B(f32), }\nexport "gpu" fn k(xs: []BadUnion) { let _ = xs; }\n', "a gpu export takes"),
        ('struct BadOpt { x: ?f32, }\nexport "gpu" fn k(xs: []BadOpt) { let _ = xs; }\n', "a gpu export takes"),
        ('import std::array;\nstruct BadArr { a: array::Array<f32>, }\nexport "gpu" fn k(xs: []BadArr) { let _ = xs; }\n', "a gpu export takes"),
        ('import std::sync;\nstruct BadAtomic64 { c: sync::AtomicU64, }\nexport "gpu" fn k(xs: []BadAtomic64) { let _ = xs; }\n', "a gpu export takes"),
        ('export "gpu" fn k(xs: []usize) { let _ = xs; }\n', "a gpu export takes"),
        ('export "gpu" fn k(xs: []isize) { let _ = xs; }\n', "a gpu export takes"),
        ('export "gpu" fn k(xs: []f64) { let _ = xs; }\n', "a gpu export takes"),
        ('export "gpu" fn k(xs: []bool) { let _ = xs; }\n', "a gpu export takes"),
        ('export "gpu" fn k(xs: []f32x8) { let _ = xs; }\n', "a gpu export takes"),
        ('struct Empty {}\nexport "gpu" fn k(xs: []Empty) { let _ = xs; }\n', "a gpu export takes"),
        ('struct Frame { a: f32x4, }\nexport "gpu" fn k(var cfg: Frame) { let _ = cfg; }\n', "a gpu export takes"),
        ('import std::sync;\nstruct Bucket { tag: sync::AtomicU32, }\nexport "gpu" fn k(b: Bucket) { let _ = b; }\n', "a gpu export takes"),
        ('struct Frame { a: f32, }\nexport "gpu" fn k(cfg: Frame) { cfg.a = cast<f32>(1.0); }\n', "cannot assign field"),
        ('struct Frame { a: f32, }\nfn mutate(var x: Frame) { x.a = cast<f32>(1.0); }\nexport "gpu" fn k(cfg: Frame) { mutate(var cfg); }\n', "must be mutable"),
        ('import std::sync;\nstruct Bucket { tag: sync::AtomicU32, v: f32, }\nexport "gpu" fn k(bs: []Bucket) { let copy = bs[0]; let _ = copy; }\n', "cannot copy an indexed atomic cell"),
        ('import std::sync;\nstruct Bucket { tag: sync::AtomicU32, v: f32, }\nexport "gpu" fn k(var out: []u32) {\n    var local = Bucket { tag: sync::atomic_u32(0), v: cast<f32>(0.0) };\n    out[0] = local.tag.load(sync::Ordering::Relaxed);\n}\n', "cannot copy atomic struct by value"),
        ('import std::gpu;\nimport std::sync;\nstruct Bucket { tag: sync::AtomicU32, v: f32, }\nexport "gpu" fn k(bs: []Bucket) {\n    var wg = gpu::group_array<[2]Bucket>();\n    wg[0] = Bucket { tag: sync::atomic_u32(1), v: cast<f32>(0.0) };\n    let _ = bs;\n}\n', "ordinary access to GPU atomic storage"),
    )
    for code, error in reject_exports:
        source.write_text(code, encoding="utf-8")
        invoke("check", source, error=error)
    for code, error in (
        ('import std::gpu;\nimport std::io;\nimport std::mem;\nstruct Empty {}\nfn f() -> gpu::Error!void {\n    var d = try gpu::open(io::blocking(), mem::page_allocator());\n    defer d.deinit(mem::page_allocator());\n    var b = try d.create_buffer<Empty>(io::blocking(), 1);\n    b.close(var d);\n    return;\n}\n', "GPU-storable"),
        ('import std::gpu;\nimport std::io;\nimport std::mem;\nfn f() -> gpu::Error!void {\n    var d = try gpu::open(io::blocking(), mem::page_allocator());\n    defer d.deinit(mem::page_allocator());\n    var b = try d.create_buffer<f64>(io::blocking(), 1);\n    b.close(var d);\n    return;\n}\n', "GPU-storable"),
        ('import std::gpu;\nimport std::io;\nimport std::mem;\nfn f() -> gpu::Error!void {\n    var d = try gpu::open(io::blocking(), mem::page_allocator());\n    defer d.deinit(mem::page_allocator());\n    var b = try d.create_buffer<usize>(io::blocking(), 1);\n    b.close(var d);\n    return;\n}\n', "GPU-storable"),
    ):
        source.write_text(code, encoding="utf-8")
        invoke("check", source, error=error)
    fixture = Path(__file__).resolve().parents[2] / "tests/behavior/fixtures/gpu/data_math.kizu"
    for target in ("metal", "spirv", "ptx"):
        for flags in ((), ("--opt", "--gpu-unchecked")):
            invoke("build", "--target", target, *flags, "-o", root / ("data_math." + target), fixture)


def exercise_main_exit_status(invoke, root):
    package = root / "exit_status"
    (package / "src" / "helper").mkdir(parents=True)
    (package / "src" / "helper" / "code.kizu").write_text(
        'pub fn main() -> u8 { return 7; }\n', encoding="utf-8",
    )
    (package / "kizu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
    main = package / "src" / "main.kizu"
    main.write_text(
        'import std;\n'
        'import app::helper;\n'
        'fn cleanup() { print("done"); }\n'
        'fn code() -> std::array::Error!u8 { return helper::main(); }\n'
        'pub fn main() -> std::process::ExitStatus {\n'
        '    defer cleanup();\n'
        '    if std::process::arg(0) |arg| {\n'
        '        if std::mem::len(arg) == 0 { return std::process::ExitStatus::Success; }\n'
        '        if code() |n| { return std::process::ExitStatus::Specific(n); } else |_| {}\n'
        '    } else |_| {}\n'
        '    return std::process::ExitStatus::Failure;\n'
        '}\n', encoding="utf-8",
    )
    binary = root / ("status.exe" if os.name == "nt" else "status")
    for flags in ((), ("--opt",)):
        invoke("build", "--target", "native", *flags, "-o", binary, package)
        for args, status in (([], 1), ([""], 0), (["value"], 7)):
            run = subprocess.run([binary, *args], capture_output=True, text=True, timeout=10)
            assert (run.returncode, run.stdout, run.stderr) == (status, "done\n", ""), (flags, run)

    main.write_text(
        'import std::process;\n'
        'fn cleanup() { print("done"); }\n'
        'fn main() -> process::Error!void {\n'
        '    defer cleanup();\n'
        '    print(try process::arg(0));\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    invoke("build", "--target", "native", "--opt", "-o", binary, package)
    failed = subprocess.run([binary], capture_output=True, text=True, timeout=10)
    assert (failed.returncode, failed.stdout, failed.stderr) == (
        1, "done\n", "runtime error: std::process::Error::ArgIndexOutOfBounds\n",
    ), failed

    standalone = root / "status.kizu"
    wasm = root / "status.wasm"
    for prefix, variant, expected in (("", "Failure", 1), ("", "Specific(209)", 209),
                                      ("process::Error!", "Specific(7)", 7)):
        standalone.write_text(
            'import std::process;\n'
            f'fn main() -> {prefix}process::ExitStatus {{\n'
            f'    return process::ExitStatus::{variant};\n'
            '}\n', encoding="utf-8",
        )
        for target in ("wasm32-wasi", "wasm32-browser"):
            invoke("build", "--target", target, "--opt", "--emit", "wasm", "-o", wasm, standalone)
            run = subprocess.run(
                ["node", "--no-warnings", "-e",
                 "const { WASI } = require('node:wasi');"
                 "const wasi = new WASI({ version: 'preview1', returnOnExit: true });"
                 "const mod = new WebAssembly.Module(require('node:fs').readFileSync(process.argv[1]));"
                 "const app = new WebAssembly.Instance(mod, { wasi_snapshot_preview1: wasi.wasiImport,"
                 "  kizu: { write() { throw Error('unexpected output'); } } });"
                 "process.exitCode = app.exports.kizu_start ? app.exports.kizu_start() : wasi.start(app);",
                 str(wasm)], capture_output=True, timeout=10,
            )
            assert (run.returncode, run.stdout, run.stderr) == (expected, b"", b""), (target, run)

    main.write_text('pub fn main() -> i64 { return 1; }\n', encoding="utf-8")
    invoke("build", "--target", "native", "-o", binary, package, error="`main` returns `i64`")
    invoke("check", package, error="`main` returns `i64`")


def exercise_file_times(invoke, root):
    fixture = root / "timestamped"
    fixture.write_bytes(b"before")
    os.utime(fixture, ns=(-1_765_432_000, -1_234_567_800))
    program = root / "file_times.kizu"
    program.write_text(
        'import std;\n'
        'fn millis(time: ?std::time::UnixTime) -> i64 {\n'
        '    let present = time orelse return 0;\n'
        '    return present.as_millis();\n'
        '}\n'
        'fn main() -> std::fs::Error!void {\n'
        '    let io = std::io::blocking();\n'
        '    let initial = try std::fs::file_times(io, "timestamped");\n'
        '    print(millis(initial.accessed));\n'
        '    print(millis(initial.modified));\n'
        '    try std::fs::write_file(io, "timestamped", "after");\n'
        '    let current = try std::fs::file_times(io, "timestamped");\n'
        '    print(millis(current.modified) > millis(initial.modified));\n'
        '    if initial.created |created| {\n'
        '        print(created.as_millis() > 0 and created.as_millis() == millis(current.created));\n'
        '    } else {\n'
        '        print(current.created == null);\n'
        '    }\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    failed = invoke("build", "--target", "wasm32-browser", program,
                    error="target wasm32-browser does not support std::fs")
    assert "target wasm32-browser does not support std::fs::" not in failed.stderr
    invoke("run", program, expected="-1766\n-1235\ntrue\ntrue")

    if os.name != "nt":
        link = root / "timestamp-link"
        link.symlink_to(fixture.name)
        os.utime(link, ns=(1_234_567_890_000_000_000, 1_234_567_890_000_000_000),
                 follow_symlinks=False)
        program.write_text(
            'import std;\n'
            'fn main() -> std::fs::Error!void {\n'
            '    let io = std::io::blocking();\n'
            '    let link = try std::fs::symlink_times(io, "timestamp-link");\n'
            '    let target = try std::fs::file_times(io, "timestamp-link");\n'
            '    let info = try std::fs::symlink_metadata(io, "timestamp-link");\n'
            '    let modified = link.modified orelse return std::fs::Error::OperationFailed;\n'
            '    let followed = target.modified orelse return std::fs::Error::OperationFailed;\n'
            '    let detail = info.times.modified orelse return std::fs::Error::OperationFailed;\n'
            '    print(modified.as_millis());\n'
            '    print(followed.after(modified));\n'
            '    print(detail.equals(modified));\n'
            '    return;\n'
            '}\n', encoding="utf-8",
        )
        invoke("run", program, expected="1234567890000\ntrue\ntrue")


def exercise_hostname_targets(invoke, root):
    program = root / "hostname.kizu"
    for call in (
        "let name = try std::process::hostname(io, var r);",
        "let allocator = std::mem::page_allocator();\n"
        "        let name = try std::process::hostname_alloc(io, allocator);\n"
        "        defer name.deinit(allocator);",
    ):
        program.write_text(
            'import std;\n'
            'fn main() -> std::process::Error!void {\n'
            '    let io = std::io::blocking();\n'
            '    region r(std::mem::page_backing()) {\n'
            f'        {call}\n'
            '        print(name.as_bytes());\n'
            '    }\n'
            '    return;\n'
            '}\n', encoding="utf-8",
        )
        for target in ("wasm32-wasi", "wasm32-browser"):
            invoke("build", "--target", target, program,
                   error=f"target {target} does not support std::process::hostname")


def exercise_current_dir_and_sleep_targets(invoke, root):
    program = root / "current_dir.kizu"
    for call in (
        "let here = try std::process::current_dir(io, var r);",
        "let allocator = std::mem::page_allocator();\n"
        "        let here = try std::process::current_dir_alloc(io, allocator);\n"
        "        defer here.deinit(allocator);",
    ):
        program.write_text(
            'import std;\n'
            'fn main() -> std::process::Error!void {\n'
            '    let io = std::io::blocking();\n'
            '    region r(std::mem::page_backing()) {\n'
            f'        {call}\n'
            '        print(here.as_bytes());\n'
            '    }\n'
            '    return;\n'
            '}\n', encoding="utf-8",
        )
        for target in ("wasm32-wasi", "wasm32-browser"):
            invoke("build", "--target", target, program,
                   error=f"target {target} does not support std::process::current_dir")
    sleeper = root / "sleep.kizu"
    sleeper.write_text(
        'import std;\n'
        'fn main() {\n'
        '    std::time::sleep(std::io::blocking(), std::time::millis(1));\n'
        '}\n', encoding="utf-8",
    )
    invoke("build", "--target", "wasm32-browser", sleeper,
           error="target wasm32-browser does not support std::time::sleep")
    invoke("build", "--target", "wasm32-wasi", "-o", root / "sleep.wat", sleeper)
    assert '"poll_oneoff"' in (root / "sleep.wat").read_text()


def exercise_virtual_io(invoke, root):
    source = Path(__file__).resolve().parent / "fixtures" / "virtual_io.kizu"
    native = root / ("virtual-io.exe" if os.name == "nt" else "virtual-io")
    invoke("build", "--target", "native", "-o", native, source)
    result = subprocess.run([native], cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b""), result
    assert not (root / "output").exists()
    wasm = root / "virtual-io.wasm"
    for flags in ((), ("--opt",), ("--opt=size",)):
        invoke("build", "--target", "wasm32-wasi", "--emit", "wasm", *flags, "-o", wasm, source)
        subprocess.run([
            "node", "-e",
            "const module_ = new WebAssembly.Module(require('node:fs').readFileSync(process.argv[1]));"
            "const host = Object.fromEntries(WebAssembly.Module.imports(module_).map(({name}) => "
            "[name, () => { throw Error('unexpected WASI call: ' + name); }]));"
            "new WebAssembly.Instance(module_, {wasi_snapshot_preview1: host}).exports._start();",
            str(wasm),
        ], check=True, timeout=5)

    replay = root / "virtual-replay.kizu"
    replay.write_text(
        'import std::crypto;\n'
        'import std::fmt;\n'
        'import std::fs;\n'
        'import std::mem;\n'
        'import std::string;\n'
        'import std::testing;\n'
        'import std::time;\n'
        'error ReplayFailure = testing::VirtualIoError or fs::Error or mem::Error;\n'
        'fn tag(err: fs::Error) -> []u8 {\n'
        '    return match err {\n'
        '        fs::Error::PermissionDenied => "PermissionDenied",\n'
        '        fs::Error::ReadFailed => "ReadFailed",\n'
        '        fs::Error::WriteFailed => "WriteFailed",\n'
        '        fs::Error::NoSpaceLeft => "NoSpaceLeft",\n'
        '        _ => "Other",\n'
        '    };\n'
        '}\n'
        'fn script(allocator: Allocator) -> ReplayFailure!string::String {\n'
        '    var out = string::new_alloc(allocator);\n'
        '    errdefer out.deinit(allocator);\n'
        '    var state = try testing::virtual_io_new(allocator, time::instant(10), time::unix(500));\n'
        '    defer state.deinit(allocator);\n'
        '    let handle = testing::virtual_io(var state);\n'
        '    try fs::create_dir_all(handle, "/work/sub");\n'
        '    try fs::write_file(handle, "/work/sub/a", "alpha");\n'
        '    try testing::advance(handle, time::millis(15));\n'
        '    try testing::inject_fs(handle, 1, testing::FsFault::WriteFailed);\n'
        '    try testing::inject_fs(handle, 0, testing::FsFault::ShortWrite(2));\n'
        '    try testing::inject_fs(handle, 0, testing::FsFault::NoSpaceLeft);\n'
        '    try testing::inject_fs(handle, 0, testing::FsFault::ReadFailed);\n'
        '    try testing::inject_fs(handle, 0, testing::FsFault::RenameDenied);\n'
        '    try fs::write_file(handle, "/work/sub/b", "beta");\n'
        '    if fs::write_file(handle, "/work/sub/b", "fail") {} else |err| {\n'
        '        try out.append_bytes_alloc(allocator, tag(err));\n'
        '        try out.append_byte_alloc(allocator, \'\\n\');\n'
        '    }\n'
        '    if fs::write_file(handle, "/work/sub/b", "short") {} else |err| {\n'
        '        try out.append_bytes_alloc(allocator, tag(err));\n'
        '        try out.append_byte_alloc(allocator, \'\\n\');\n'
        '    }\n'
        '    if fs::write_file(handle, "/work/sub/b", "full") {} else |err| {\n'
        '        try out.append_bytes_alloc(allocator, tag(err));\n'
        '        try out.append_byte_alloc(allocator, \'\\n\');\n'
        '    }\n'
        '    try fs::write_file(handle, "/work/sub/b", "restored");\n'
        '    if fs::read_file_alloc(handle, allocator, "/work/sub/b", mem::Limit::Unlimited) |d| {\n'
        '        d.deinit(allocator);\n'
        '    } else |err| {\n'
        '        try out.append_bytes_alloc(allocator, tag(err));\n'
        '        try out.append_byte_alloc(allocator, \'\\n\');\n'
        '    }\n'
        '    if fs::rename(handle, "/work/sub/b", "/work/sub/c") {} else |err| {\n'
        '        try out.append_bytes_alloc(allocator, tag(err));\n'
        '        try out.append_byte_alloc(allocator, \'\\n\');\n'
        '    }\n'
        '    try fs::rename(handle, "/work/sub/b", "/work/sub/c");\n'
        '    time::sleep(handle, time::millis(7));\n'
        '    let entries = try fs::read_dir_alloc(handle, allocator, "/work/sub");\n'
        '    defer entries.deinit(allocator);\n'
        '    var i = 0;\n'
        '    while entries.at(i) |entry| {\n'
        '        try out.append_bytes_alloc(allocator, entry.name.as_bytes());\n'
        '        try out.append_byte_alloc(allocator, \'=\');\n'
        '        let body = try fs::read_file_alloc(handle, allocator, entry.path.as_bytes(), mem::Limit::Unlimited);\n'
        '        defer body.deinit(allocator);\n'
        '        try out.append_bytes_alloc(allocator, body.as_bytes());\n'
        '        try out.append_byte_alloc(allocator, \'\\n\');\n'
        '        i = i + 1;\n'
        '    }\n'
        '    try fmt::append_i64_alloc(allocator, var out, time::monotonic_nanos(handle));\n'
        '    try out.append_byte_alloc(allocator, \',\');\n'
        '    try fmt::append_i64_alloc(allocator, var out, time::unix_millis(handle));\n'
        '    return move out;\n'
        '}\n'
        'fn main() -> ReplayFailure!void {\n'
        '    let allocator = mem::page_allocator();\n'
        '    let a = try script(allocator);\n'
        '    defer a.deinit(allocator);\n'
        '    let b = try script(allocator);\n'
        '    defer b.deinit(allocator);\n'
        '    testing::expect(mem::equal_bytes(a.as_bytes(), b.as_bytes()));\n'
        '    var digest = [32]u8{};\n'
        '    let view = digest.as_mut_bytes();\n'
        '    crypto::blake3(a.as_bytes(), var view);\n'
        '    let hex = "0123456789abcdef";\n'
        '    var encoded = string::new_alloc(allocator);\n'
        '    defer encoded.deinit(allocator);\n'
        '    for 0..32 |index| {\n'
        '        let byte = view[index];\n'
        '        try encoded.append_byte_alloc(allocator, hex[cast<i64>(byte >> 4)]);\n'
        '        try encoded.append_byte_alloc(allocator, hex[cast<i64>(byte & 15)]);\n'
        '    }\n'
        '    print(a.as_bytes());\n'
        '    print(encoded.as_bytes());\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    replay_native = root / ("virtual-replay.exe" if os.name == "nt" else "virtual-replay")
    invoke("build", "--target", "native", "-o", replay_native, replay)
    native_run = subprocess.run([replay_native], cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    assert native_run.returncode == 0 and native_run.stderr == b"", native_run
    assert native_run.stdout, "empty replay transcript"
    replay_wasm = root / "virtual-replay.wasm"
    for flags in ((), ("--opt",), ("--opt=size",)):
        invoke("build", "--target", "wasm32-wasi", "--emit", "wasm", *flags, "-o", replay_wasm, replay)
        wasi_run = subprocess.run([
            "node", "-e",
            "const mod = new WebAssembly.Module(require('node:fs').readFileSync(process.argv[1]));"
            "let mem = null;"
            "const chunks = [];"
            "const imports = WebAssembly.Module.imports(mod).map(({name}) => name);"
            "const host = Object.fromEntries(imports.map((name) => {"
            "  if (name === 'fd_write') {"
            "    return [name, (fd, iovs, count, nwritten) => {"
            "      if (fd !== 1) throw Error('unexpected fd_write fd: ' + fd);"
            "      const dv = new DataView(mem.buffer);"
            "      let total = 0;"
            "      for (let i = 0; i < count; i++) {"
            "        const ptr = dv.getUint32(iovs + i * 8, true);"
            "        const len = dv.getUint32(iovs + i * 8 + 4, true);"
            "        chunks.push(Buffer.from(new Uint8Array(mem.buffer, ptr, len)));"
            "        total += len;"
            "      }"
            "      dv.setUint32(nwritten, total, true);"
            "      return 0;"
            "    }];"
            "  }"
            "  return [name, () => { throw Error('unexpected WASI call: ' + name); }];"
            "}));"
            "const inst = new WebAssembly.Instance(mod, {wasi_snapshot_preview1: host});"
            "mem = inst.exports.memory;"
            "inst.exports._start();"
            "process.stdout.write(Buffer.concat(chunks));",
            str(replay_wasm),
        ], capture_output=True, timeout=5)
        assert wasi_run.returncode == 0 and wasi_run.stderr == b"", (flags, wasi_run)
        assert wasi_run.stdout == native_run.stdout, (flags, wasi_run.stdout, native_run.stdout)

    browser_pure = root / "virtual-browser-pure.kizu"
    browser_pure.write_text(
        'import std::mem;\n'
        'import std::testing;\n'
        'import std::time;\n'
        'fn main() -> testing::VirtualIoError!void {\n'
        '    let allocator = mem::page_allocator();\n'
        '    var state = try testing::virtual_io_new(allocator, time::instant(0), time::unix(0));\n'
        '    defer state.deinit(allocator);\n'
        '    let handle = testing::virtual_io(var state);\n'
        '    try testing::inject_fs(handle, 0, testing::FsFault::DenyOpen);\n'
        '    try testing::advance(handle, time::millis(5));\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    browser_wasm = root / "virtual-browser-pure.wasm"
    invoke("build", "--target", "wasm32-browser", "--emit", "wasm", "-o", browser_wasm, browser_pure)
    subprocess.run([
        "node", "-e",
        "const mod = new WebAssembly.Module(require('node:fs').readFileSync(process.argv[1]));"
        "const inst = new WebAssembly.Instance(mod, {kizu: {write() { throw Error('unexpected output'); }}});"
        "if (inst.exports.kizu_start() !== 0) throw Error('non-zero exit');",
        str(browser_wasm),
    ], check=True, timeout=5)

    program = root / "virtual-owner.kizu"
    setup = (
        '    let allocator = std::mem::page_allocator();\n'
        '    var state = try std::testing::virtual_io_new(allocator, std::time::instant(0), std::time::unix(0));\n'
    )
    for target, operation, capability in (
        ("wasm32-browser", 'try std::testing::inject_fs(handle, 0, std::testing::FsFault::DenyOpen); try std::fs::write_file(handle, "out", "data");', "std::fs"),
        ("wasm32-wasi", 'try std::testing::inject_fs(handle, 0, std::testing::FsFault::DenyOpen); let file = try std::fs::create(handle, "out"); file.deinit();', "std::fs::File"),
        ("wasm32-wasi", 'let dir = try std::fs::open_dir(handle, "."); dir.deinit();', "std::fs::ReadDir"),
        ("wasm32-wasi", 'let _ = try std::fs::file_metadata(handle, ".");', "std::fs::FileMetadata"),
        ("wasm32-wasi", 'try std::fs::write_file_atomic_alloc(handle, allocator, "out", "data");', "std::fs::File"),
        ("wasm32-wasi", 'try std::fs::set_permissions(handle, ".", 0o755);', "std::fs::set_permissions"),
        ("wasm32-wasi", 'let tmp = try std::fs::temp_dir_alloc(handle, allocator); tmp.deinit(allocator);', "std::fs::temp_dir"),
    ):
        program.write_text(
            'import std;\n'
            'error Failure = std::testing::VirtualIoError or std::fs::Error;\n'
            'fn main() -> Failure!void {\n' + setup +
            '    defer state.deinit(allocator);\n'
            '    let handle = std::testing::virtual_io(var state);\n'
            f'    {operation}\n'
            '    return;\n'
            '}\n', encoding="utf-8",
        )
        invoke("build", "--target", target, program, error=f"target {target} does not support {capability}")
    program.write_text(
        'import std;\n'
        'fn leak() -> std::testing::VirtualIoError!Io {\n' + setup +
        '    defer state.deinit(allocator);\n'
        '    return std::testing::virtual_io(var state);\n'
        '}\n'
        'fn main() -> std::testing::VirtualIoError!void {\n'
        '    let handle = try leak();\n'
        '    print(std::time::monotonic_millis(handle));\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    invoke("check", program, error="returns a value tied to local state and cannot escape")
    program.write_text(
        'import std;\n'
        'fn main() -> std::testing::VirtualIoError!void {\n' + setup +
        '    let handle = std::testing::virtual_io(var state);\n'
        '    state.deinit(allocator);\n'
        '    print(std::time::monotonic_millis(handle));\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    invoke("check", program, error="cannot be moved while borrowed")
    program.write_text(
        'import std;\n'
        'fn leak() -> std::testing::VirtualIoError!std::testing::VirtualIo {\n'
        '    var storage = [512]u8{};\n'
        '    let bytes = storage.as_mut_bytes();\n'
        '    let allocator = std::mem::fixed_buffer(var bytes);\n'
        '    let owner = try std::testing::virtual_io_new(allocator, std::time::instant(0), std::time::unix(0));\n'
        '    return move owner;\n'
        '}\n'
        'fn main() -> std::testing::VirtualIoError!void {\n'
        '    let owner = try leak();\n'
        '    owner.deinit(std::mem::page_allocator());\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    invoke("check", program, error="allocated from a tied allocator and cannot escape")
    program.write_text(
        'import std;\n'
        'fn main() { let handle = std::internal::builtin::io_virtual(4); print(std::time::unix_millis(handle)); }\n',
        encoding="utf-8",
    )
    invoke("check", program, error="is internal to `std`")
    program.write_text(
        'import std;\n'
        'fn main() -> std::testing::VirtualIoError!void {\n' + setup +
        '    defer state.deinit(allocator);\n'
        '    let handle = std::testing::virtual_io(var state);\n'
        '    try std::testing::set_wall(handle, std::time::unix(9223372036854775807));\n'
        '    std::time::sleep(handle, std::time::millis(1));\n'
        '    return;\n'
        '}\n', encoding="utf-8",
    )
    invoke("run", program, error="virtual clock overflow")
    invoke("build", "--target", "wasm32-browser", program,
           error="target wasm32-browser does not support std::time::sleep")


def exercise_shutdown_wakeup(invoke, root):
    source = Path(__file__).resolve().parent / "fixtures" / "shutdown_wakeup.kizu"
    binary = root / ("shutdown-wakeup.exe" if os.name == "nt" else "shutdown-wakeup")
    invoke("build", "--target", "native", "-o", binary, source)
    if os.name == "nt":
        return
    child = subprocess.Popen([binary], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pending = b""

    def next_line(signum, budget):
        nonlocal pending
        deadline = time.monotonic() + budget
        while b"\n" not in pending:
            remaining = deadline - time.monotonic()
            assert remaining > 0, f"no wakeup within {budget}s after {pending!r}"
            if signum is not None:
                child.send_signal(signum)
            ready, _, _ = select.select([child.stdout], [], [], min(0.1, remaining))
            if ready:
                chunk = os.read(child.stdout.fileno(), 4096)
                assert chunk, f"rc={child.wait(timeout=5)} stderr={child.stderr.read()!r}"
                pending += chunk
        line, _, pending = pending.partition(b"\n")
        return line.decode()

    try:
        assert next_line(None, 30) == "poller"
        for expected, signum in (
            ("accept", signal.SIGTERM),
            ("server", signal.SIGINT),
            ("sleep", signal.SIGTERM),
            ("done", signal.SIGINT),
        ):
            assert next_line(signum, 3) == expected, expected
        child.wait(timeout=10)
        assert child.returncode == 0, f"rc={child.returncode} stderr={child.stderr.read()!r}"
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def exercise_stdio_write_errors(invoke, root):
    source = Path(__file__).resolve().parent / "fixtures" / "stdio_write_errors.kizu"
    program = root / ("stdio-errors.exe" if os.name == "nt" else "stdio-errors")
    invoke("build", "--target", "native", "-o", program, source)

    normal = subprocess.run([program], capture_output=True, timeout=10)
    assert (normal.returncode, normal.stdout, normal.stderr) == (
        0, b"small" + bytes(16384), b"stderr",
    )

    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        broken = subprocess.run([program], stdout=write_end, stderr=write_end, timeout=10)
        assert broken.returncode == 10, broken
    finally:
        os.close(write_end)

    with source.open("rb") as read_only:
        failed = subprocess.run([program], stdout=read_only, stderr=read_only, timeout=10)
        assert failed.returncode == 11, failed


def exercise_temp_dir_and_shutdown(invoke, root):
    temp_program = root / "temp_dir.kizu"
    for call in (
        "let dir = try std::fs::temp_dir(io, var r);",
        "let allocator = std::mem::page_allocator();\n"
        "        let dir = try std::fs::temp_dir_alloc(io, allocator);\n"
        "        defer dir.deinit(allocator);",
    ):
        temp_program.write_text(
            'import std;\n'
            'fn main() -> std::fs::Error!void {\n'
            '    let io = std::io::blocking();\n'
            '    region r(std::mem::page_backing()) {\n'
            f'        {call}\n'
            '        print(dir.as_bytes());\n'
            '    }\n'
            '    return;\n'
            '}\n', encoding="utf-8",
        )
        for target in ("wasm32-wasi", "wasm32-browser"):
            invoke("build", "--target", target, temp_program,
                   error=f"target {target} does not support std::fs::temp_dir")

    if os.name != "nt":
        temp_bin = root / "temp-dir-check"
        invoke("build", "--target", "native", "-o", temp_bin, temp_program)
        custom_env = dict(os.environ)
        custom_env["TMPDIR"] = "/custom/kizu-tmp"
        got = subprocess.run([temp_bin], env=custom_env, text=True, capture_output=True, timeout=10, check=True)
        assert got.stdout.strip() == "/custom/kizu-tmp", got.stdout
        empty_env = dict(os.environ)
        empty_env["TMPDIR"] = ""
        fallback = subprocess.run([temp_bin], env=empty_env, text=True, capture_output=True, timeout=10, check=True)
        assert fallback.stdout.strip() == "/tmp", fallback.stdout

    shutdown_diag = root / "shutdown_diag.kizu"
    for call, capability in (
        ("try std::process::install_shutdown_handler(io);", "std::process::install_shutdown_handler"),
        ("print(std::process::shutdown_requested(io));", "std::process::shutdown_requested"),
        ("std::process::clear_shutdown_request(io);", "std::process::clear_shutdown_request"),
    ):
        shutdown_diag.write_text(
            'import std;\n'
            'fn main() -> std::process::Error!void {\n'
            '    let io = std::io::blocking();\n'
            f'    {call}\n'
            '    return;\n'
            '}\n', encoding="utf-8",
        )
        for target in ("wasm32-wasi", "wasm32-browser"):
            invoke("build", "--target", target, shutdown_diag,
                   error=f"target {target} does not support {capability}")

    source = Path(__file__).resolve().parent / "fixtures" / "shutdown_signal.kizu"
    binary = root / ("shutdown-signal.exe" if os.name == "nt" else "shutdown-signal")
    invoke("build", "--target", "native", "-o", binary, source)
    if os.name == "nt":
        checked = subprocess.run(
            [binary, "--check-install"], text=True, capture_output=True, timeout=10, check=True,
        )
        assert checked.stdout.strip() == "installed", checked.stdout
        return

    child = subprocess.Popen(
        [binary], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert child.stdout.readline().strip() == "ready"
        child.send_signal(signal.SIGTERM)
        assert child.stdout.readline().strip() == "sigterm"
        assert child.stdout.readline().strip() == "cleared"
        child.send_signal(signal.SIGINT)
        assert child.stdout.readline().strip() == "sigint"
        _, stderr = child.communicate(timeout=10)
        assert child.returncode == 0, f"rc={child.returncode} stderr={stderr}"
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def elf_functions(image):
    shoff, = struct.unpack_from("<Q", image, 0x28)
    shentsize, shnum = struct.unpack_from("<HH", image, 0x3A)
    sections = [struct.unpack_from("<IIQQQQIIQQ", image, shoff + index * shentsize) for index in range(shnum)]
    symtab = next(section for section in sections if section[1] == 2)
    strtab = sections[symtab[6]]
    found = {}
    for offset in range(symtab[4], symtab[4] + symtab[5], 24):
        name_at, info, _, shndx, value, size = struct.unpack_from("<IBBHQQ", image, offset)
        if info & 0x0F == 2:
            start = strtab[4] + name_at
            text = sections[shndx][4] + value
            found[image[start:image.index(b"\0", start)]] = image[text:text + size]
    return found


def evex_512_count(code):
    return sum(
        1 for index in range(len(code) - 3)
        if code[index] == 0x62 and code[index + 1] & 0x0C == 0 and code[index + 1] & 0x03
        and code[index + 2] & 0x04 and code[index + 3] & 0x60 == 0x40
    )


def evex_opcode_count(code, map_id, opcode, ll=None):
    count = 0
    for index in range(len(code) - 4):
        if (
            code[index] == 0x62
            and (code[index + 1] & 0x0C) == 0
            and (code[index + 1] & 0x03) == map_id
            and (code[index + 2] & 0x04) != 0
            and code[index + 4] == opcode
        ):
            if ll is None or ((code[index + 3] >> 5) & 0x3) == ll:
                count += 1
    return count


def arm64_sdot_count(code):
    count = 0
    for index in range(0, len(code) - 3, 4):
        word = struct.unpack_from("<I", code, index)[0]
        if (word & 0xBFE0FC00) == 0x0E809400:
            count += 1
    return count


def exercise_target_cpu_multiversion(invoke, root):
    program = root / "multiversion.kizu"
    program.write_text(
        'import std::simd;\n'
        'fn baseline_add(a: []u8, b: []i8) -> i32 {\n'
        '    let d = simd::udot_u8_i8x16(simd::splat_i32x4(0), simd::load_u8x16(a, 0), simd::load_i8x16(b, 0));\n'
        '    return simd::reduce_add_i32x4(d);\n'
        '}\n'
        '@target_cpu("x86-64-v4")\n'
        'fn v4_fma_kernel(a: []f64, b: []f64) -> f64 {\n'
        '    let va = simd::load_f64x8(a, 0);\n'
        '    let vb = simd::load_f64x8(b, 0);\n'
        '    return simd::reduce_add_f64x8(simd::fma_f64x8(va, vb, simd::splat_f64x8(1.0)));\n'
        '}\n'
        '@target_cpu("x86-64-v4-vnni")\n'
        'fn vnni_kernel(a: []u8, b: []i8) -> i32 {\n'
        '    let d = simd::udot_u8_i8x64(simd::splat_i32x16(0), simd::load_u8x64(a, 0), simd::load_i8x64(b, 0));\n'
        '    return simd::reduce_add_i32x16(d);\n'
        '}\n'
        '@target_cpu("aarch64-dotprod")\n'
        'fn arm_dp_kernel(b: []i8) -> i32 {\n'
        '    let d = simd::sdot_i8x16(simd::splat_i32x4(0), simd::load_i8x16(b, 0), simd::load_i8x16(b, 0));\n'
        '    return simd::reduce_add_i32x4(d);\n'
        '}\n'
        'fn main() {\n'
        '    var a = [64]u8{};\n'
        '    var b = [64]i8{};\n'
        '    a[0] = 255;\n'
        '    b[0] = -128;\n'
        '    let x = [8]f64{ 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0 };\n'
        '    let y = [8]f64{ 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0 };\n'
        '    var out: i32 = baseline_add(a.as_bytes(), b.as_slice());\n'
        '    if std::target::runtime_has_avx512_vnni() {\n'
        '        out = vnni_kernel(a.as_bytes(), b.as_slice());\n'
        '    }\n'
        '    if std::target::runtime_has_avx512() {\n'
        '        let _ = v4_fma_kernel(x.as_slice(), y.as_slice());\n'
        '    }\n'
        '    if std::target::runtime_has_dotprod() {\n'
        '        let _ = arm_dp_kernel(b.as_slice());\n'
        '    }\n'
        '    print(out);\n'
        '}\n', encoding="utf-8",
    )
    x86_obj = root / "multiversion-x86.o"
    invoke("build", "--target", "native", "--triple", "x86_64-unknown-linux-gnu", "--cpu", "baseline",
           "--opt", "--emit", "unit-obj", "-o", x86_obj, program)
    x86_funcs = elf_functions(x86_obj.read_bytes())
    assert b"main" in x86_funcs, sorted(x86_funcs)
    assert b"kz_v4_fma_kernel" in x86_funcs, "v4 kernel was unexpectedly inlined or missing"
    assert b"kz_vnni_kernel" in x86_funcs, "vnni kernel was unexpectedly inlined or missing"
    for name, code in x86_funcs.items():
        if name not in (b"kz_v4_fma_kernel", b"kz_vnni_kernel"):
            assert evex_512_count(code) == 0, (name, "leaked EVEX 512-bit code")
    assert evex_opcode_count(x86_funcs[b"kz_v4_fma_kernel"], 2, 0xB8, ll=2) >= 1, "v4 kernel missing EVEX vfmadd231pd zmm"
    assert evex_opcode_count(x86_funcs[b"kz_vnni_kernel"], 2, 0x50, ll=2) >= 1, "vnni kernel missing EVEX vpdpbusd zmm"

    arm_obj = root / "multiversion-arm64.o"
    invoke("build", "--target", "native", "--triple", "aarch64-unknown-linux-gnu", "--cpu", "baseline",
           "--opt", "--emit", "unit-obj", "-o", arm_obj, program)
    arm_funcs = elf_functions(arm_obj.read_bytes())
    assert b"main" in arm_funcs, sorted(arm_funcs)
    assert b"kz_arm_dp_kernel" in arm_funcs, "aarch64-dotprod kernel was unexpectedly inlined or missing"
    for name, code in arm_funcs.items():
        if name != b"kz_arm_dp_kernel":
            assert arm64_sdot_count(code) == 0, (name, "leaked arm64 sdot")
    assert arm64_sdot_count(arm_funcs[b"kz_arm_dp_kernel"]) >= 1, "aarch64-dotprod kernel missing sdot"

    invoke("build", "--target", "wasm32-wasi", "--cpu", "x86-64-v4-vnni", program,
           error="--cpu x86-64-v4-vnni requires an x86_64 target")
    invoke("run", "--opt", program, expected="-32640")


def exercise_cpu_feature_select(invoke, root):
    program = root / "cpu_select.kizu"
    program.write_text(
        'import std::simd;\n'
        'fn scale(var data: []f64, factor: f64) -> void {\n'
        '    comptime if std::target::has_avx512() {\n'
        '        let v = simd::load_f64x8(data, 0);\n'
        '        simd::store_f64x8(var data, 0, simd::fma_f64x8(v, simd::splat_f64x8(factor), v));\n'
        '    } else {\n'
        '        let v = simd::load_f64x4(data, 0);\n'
        '        simd::store_f64x4(var data, 0, simd::fma_f64x4(v, simd::splat_f64x4(factor), v));\n'
        '    }\n'
        '}\n'
        'fn main() {\n'
        '    var buffer = [8]f64{ 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0 };\n'
        '    scale(var buffer.as_mut_slice(), 2.0);\n'
        '    comptime if std::target::has_avx2() and !std::target::has_avx512() { print("avx2"); }\n'
        '    comptime if std::target::has_avx512() { print("avx512"); }\n'
        '    print(buffer[0]);\n'
        '}\n', encoding="utf-8",
    )
    for cpu, wide in (("baseline", False), ("x86-64-v3", False), ("x86-64-v4", True)):
        for opt in ((), ("--opt",)):
            output = root / f"cpu_select-{cpu}.o"
            invoke("build", "--target", "native", "--triple", "x86_64-unknown-linux-gnu", "--cpu", cpu,
                   *opt, "--emit", "unit-obj", "-o", output, program)
            image = output.read_bytes()
            functions = elf_functions(image)
            assert b"main" in functions, (cpu, opt, sorted(functions))
            if not opt:
                assert (b"f64x8" in image) == wide, (cpu, sorted(functions))
                assert (b"f64x4" in image) != wide, (cpu, sorted(functions))
            evex = [name for name, code in functions.items() if evex_512_count(code)]
            assert bool(evex) == wide, (cpu, opt, evex)
    invoke("build", "--target", "wasm32-wasi", "--cpu", "x86-64-v4", program,
           error="--cpu x86-64-v4 requires an x86_64 target")
    invoke("check", "--target", "wasm32-wasi", "--cpu", "x86-64-v3", program,
           error="--cpu x86-64-v3 requires an x86_64 target")
    host_x86 = platform.machine().lower() in {"x86_64", "amd64"}
    invoke("run", program, expected="3.0")
    invoke("check", "--cpu", "baseline", program)
    if host_x86:
        invoke("check", "--cpu", "x86-64-v4", program)
    else:
        invoke("check", "--cpu", "x86-64-v4", program, error="--cpu x86-64-v4 requires an x86_64 target")


def parse_elf64_exec(image):
    assert image[:4] == b"\x7fELF", image[:4]
    ei_class, ei_data = image[4], image[5]
    assert (ei_class, ei_data) == (2, 1), (ei_class, ei_data)
    e_type, e_machine, _, e_entry, e_phoff, e_shoff = struct.unpack_from("<HHIQQQ", image, 16)
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", image, 54)
    phdrs = [
        struct.unpack_from("<IIQQQQQQ", image, e_phoff + i * e_phentsize)
        for i in range(e_phnum)
    ]
    shdrs = [
        struct.unpack_from("<IIQQQQIIQQ", image, e_shoff + i * e_shentsize)
        for i in range(e_shnum)
    ]
    shstr = shdrs[e_shstrndx]
    sections = {}
    for sh in shdrs:
        start = shstr[4] + sh[0]
        name = image[start:image.index(b"\0", start)]
        sections[name] = sh
    symtab = sections[b".symtab"]
    strtab = shdrs[symtab[6]]
    symbols = {}
    for off in range(symtab[4], symtab[4] + symtab[5], 24):
        name_at, info, _, shndx, value, size = struct.unpack_from("<IBBHQQ", image, off)
        if name_at == 0:
            continue
        start = strtab[4] + name_at
        name = image[start:image.index(b"\0", start)]
        symbols[name] = (value, size, shndx, info)
    return {
        "type": e_type,
        "machine": e_machine,
        "entry": e_entry,
        "phdrs": phdrs,
        "sections": sections,
        "symbols": symbols,
    }


def exercise_aarch64_freestanding(invoke, root):
    kernel = root / "hello_kernel.kizu"
    kernel.write_text(
        'import std::aarch64;\n'
        'import std::mem;\n'
        'const UART0_DR: usize = 0x09000000;\n'
        'const PSCI_SYSTEM_OFF: u64 = 0x84000008;\n'
        'fn uart_puts(bytes: []u8) {\n'
        '    for 0..mem::len(bytes) |i| {\n'
        '        unsafe aarch64::mmio_write_u8(UART0_DR, bytes[i]);\n'
        '    }\n'
        '}\n'
        'fn main() {\n'
        '    comptime if !std::target::is_freestanding() or !std::target::is_arm64() or std::target::is_native() {\n'
        '        let wrong_target: i64 = "expected aarch64-freestanding";\n'
        '    }\n'
        '    let el = unsafe aarch64::mrs(aarch64::SysReg::CurrentEl);\n'
        '    unsafe aarch64::mmio_write_u32(UART0_DR + 0x24, cast<u32>(el & 0xFF));\n'
        '    unsafe aarch64::mmio_write_u32(UART0_DR + 0x24, 1);\n'
        '    let msg = "hello\\n";\n'
        '    var pad = [1]u8{};\n'
        '    pad[0] = 1;\n'
        '    var buf = [24]u8{};\n'
        '    for 0..mem::len(msg) |i| { buf[i] = msg[i]; }\n'
        '    var copy = buf;\n'
        '    let view = copy.as_bytes();\n'
        '    uart_puts(view[0..mem::len(msg)]);\n'
        '    let _ = pad[0];\n'
        '    aarch64::dsb_sy();\n'
        '    aarch64::isb();\n'
        '    aarch64::nop();\n'
        '    let _ = unsafe aarch64::hvc(PSCI_SYSTEM_OFF, 0, 0, 0);\n'
        '    while true { aarch64::wfi(); }\n'
        '}\n',
        encoding="utf-8",
    )
    invoke("check", "--target", "aarch64-freestanding", kernel)

    out_elf = root / "hello_kernel.elf"
    invoke("build", "--target", "aarch64-freestanding", "--opt", "-o", out_elf, kernel)
    image = out_elf.read_bytes()
    elf = parse_elf64_exec(image)
    assert elf["type"] == 2 and elf["machine"] == 183, (elf["type"], elf["machine"])
    assert elf["entry"] == 0x40080000, hex(elf["entry"])
    assert len(elf["phdrs"]) == 2, elf["phdrs"]
    rx_phdr, rw_phdr = elf["phdrs"]
    assert (rx_phdr[0], rx_phdr[1], rx_phdr[3], rx_phdr[4]) == (1, 5, 0x40080000, 0x40080000), rx_phdr
    assert (rw_phdr[0], rw_phdr[1]) == (1, 6) and rw_phdr[6] >= 65536, rw_phdr
    assert elf["symbols"][b"_start"][0] == 0x40080000
    assert elf["symbols"][b"__stack_top"][0] % 16 == 0
    assert elf["symbols"][b"__stack_top"][0] - elf["symbols"][b"__bss_start"][0] >= 65536
    assert b"hello\n" in image

    text_sh = elf["sections"][b".text"]
    text_bytes = image[text_sh[4]:text_sh[4] + text_sh[5]]
    insns = [struct.unpack_from("<I", text_bytes, off)[0] for off in range(0, len(text_bytes), 4)]
    assert 0xD5033F9F in insns
    assert 0xD5033FDF in insns
    assert 0xD4000002 in insns
    assert 0xD503207F in insns
    assert any((w & 0xFFFFFFE0) == 0xD5384240 for w in insns)
    str_w_count = sum(1 for w in insns if (w & 0xFFC00000) == 0xB9000000)
    assert str_w_count >= 2, str_w_count

    qemu = shutil.which("qemu-system-aarch64")
    if qemu:
        ran = subprocess.run(
            [qemu, "-M", "virt", "-cpu", "cortex-a57", "-nographic", "-kernel", str(out_elf)],
            capture_output=True, timeout=15,
        )
        assert ran.returncode == 0 and ran.stdout == b"hello\n", (ran.returncode, ran.stdout, ran.stderr)

    custom = root / "custom_entry.kizu"
    custom.write_text(
        'import std::aarch64;\n'
        'fn kmain() {\n'
        '    let v = unsafe aarch64::mrs_raw<49152>();\n'
        '    unsafe aarch64::msr_raw<49664>(v);\n'
        '    let _ = unsafe aarch64::smc(0x84000008, 0, 0, 0);\n'
        '    aarch64::ic_iallu();\n'
        '    if v == 1 { unsafe aarch64::jump(0x40080000, 0x40000000); }\n'
        '    while true { aarch64::wfe(); }\n'
        '}\n',
        encoding="utf-8",
    )
    custom_elf = root / "custom.elf"
    invoke(
        "build", "--target", "aarch64-freestanding",
        "--load-addr", "0x80000000", "--entry", "kmain",
        "-o", custom_elf, custom,
    )
    c_img = custom_elf.read_bytes()
    c_elf = parse_elf64_exec(c_img)
    assert c_elf["entry"] == 0x80000000, hex(c_elf["entry"])
    c_text_sh = c_elf["sections"][b".text"]
    c_text = c_img[c_text_sh[4]:c_text_sh[4] + c_text_sh[5]]
    c_insns = [struct.unpack_from("<I", c_text, off)[0] for off in range(0, len(c_text), 4)]
    assert 0xD4000003 in c_insns
    assert 0xD503205F in c_insns
    assert 0xD508751F in c_insns
    assert 0xD61F0020 in c_insns
    bl_off = 15 * 4
    bl_word = struct.unpack_from("<I", c_text, bl_off)[0]
    assert (bl_word >> 26) == 0b100101, hex(bl_word)
    imm26 = bl_word & 0x03FFFFFF
    if imm26 & 0x02000000:
        imm26 -= 0x04000000
    bl_target = 0x80000000 + bl_off + imm26 * 4
    assert bl_target == c_elf["symbols"][b"kz_kmain"][0], (hex(bl_target), hex(c_elf["symbols"][b"kz_kmain"][0]))

    invoke("build", "--target", "aarch64-freestanding", kernel)
    default_elf = root / "target" / "aarch64-freestanding" / "hello_kernel.elf"
    assert default_elf.is_file()

    invoke("build", "--target", "aarch64-freestanding", "--load-addr", "nothex", kernel,
           error="--load-addr expects a 64-bit hex address")
    invoke("build", "--target", "aarch64-freestanding", "--load-addr", "0x40080001", kernel,
           error="16-byte aligned")
    invoke("build", "--target", "aarch64-freestanding", "--entry", "nonexistent", kernel,
           error="not found")

    exc_kernel = root / "exc_kernel.kizu"
    exc_kernel.write_text(
        'import std::aarch64;\n'
        'const UART0_DR: usize = 0x09000000;\n'
        'const PSCI_SYSTEM_OFF: u64 = 0x84000008;\n'
        'pub fn aarch64_exception_handler(kind: u64, esr: u64, elr: u64, far: u64) {\n'
        '    let _ = esr;\n'
        '    let _ = elr;\n'
        '    if kind == 0 and far == 1 {\n'
        '        unsafe aarch64::mmio_write_u8(UART0_DR, 0x4F);\n'
        '        unsafe aarch64::mmio_write_u8(UART0_DR, 0x4B);\n'
        '        unsafe aarch64::mmio_write_u8(UART0_DR, 0x0A);\n'
        '    }\n'
        '    let _ = unsafe aarch64::hvc(PSCI_SYSTEM_OFF, 0, 0, 0);\n'
        '    while true { aarch64::wfi(); }\n'
        '}\n'
        'fn main() {\n'
        '    unsafe aarch64::irq_enable();\n'
        '    let _ = unsafe aarch64::mmio_read_u64(1);\n'
        '    while true { aarch64::wfi(); }\n'
        '}\n',
        encoding="utf-8",
    )
    exc_elf = root / "exc_kernel.elf"
    invoke("build", "--target", "aarch64-freestanding", "--opt", "-o", exc_elf, exc_kernel)
    exc_parsed = parse_elf64_exec(exc_elf.read_bytes())
    assert exc_parsed["symbols"][b"__aarch64_vectors"][0] % 2048 == 0
    if qemu:
        ran_exc = subprocess.run(
            [qemu, "-M", "virt", "-cpu", "cortex-a57", "-nographic", "-kernel", str(exc_elf)],
            capture_output=True, timeout=15,
        )
        assert ran_exc.returncode == 0 and ran_exc.stdout == b"OK\n", (ran_exc.returncode, ran_exc.stdout, ran_exc.stderr)

    hosted = root / "hosted_in_freestanding.kizu"
    hosted.write_text('fn main() { print("nope"); }\n', encoding="utf-8")
    invoke("build", "--target", "aarch64-freestanding", hosted, error="undefined symbol")


def exercise_opt_levels(invoke, root):
    program = Path(__file__).resolve().parents[2] / "examples" / "std_json_decode.kizu"
    expected = invoke("run", program).stdout
    for flag in ("--opt", "--opt=speed", "--opt=size"):
        assert invoke("run", flag, program).stdout == expected, flag
    sizes = {}
    wasmtime = shutil.which("wasmtime")
    for name, flags in (("none", ()), ("opt", ("--opt",)), ("speed", ("--opt=speed",)), ("size", ("--opt=size",))):
        output = root / f"json-{name}.wasm"
        invoke("build", "--target", "wasm32-wasi", "--emit", "wasm", *flags, "-o", output, program)
        sizes[name] = output.read_bytes()
        if wasmtime:
            ran = subprocess.run(
                [wasmtime, "run", "-C", "parallel-compilation=n", output],
                capture_output=True, text=True, timeout=60,
            )
            assert ran.returncode == 0 and ran.stdout == expected, (name, ran.stdout, ran.stderr)
        output.unlink()
    assert sizes["opt"] == sizes["speed"]
    assert len(sizes["size"]) < len(sizes["none"]) < len(sizes["opt"]), {k: len(v) for k, v in sizes.items()}
    for target in ("native", "wasm32-wasi", "wasm32-browser", "aarch64-freestanding"):
        invoke("build", "--target", target, "--opt", "--opt=size", program, error="duplicate --opt")
    invoke("build", "--target", "wasm32-wasi", "--opt=fast", program, error="invalid wasm build arguments")
    invoke("run", "--opt=fast", program, error="invalid command arguments")
    suffix = ".exe" if os.name == "nt" else ""
    for name, flag, mode in (("size", "--opt=size", "opt-size"), ("speed", "--opt=speed", "opt"), ("bare", "--opt", "opt")):
        output = root / f"json-native-{name}{suffix}"
        invoke("build", "--target", "native", flag, "-o", output, program)
        metadata = json.loads(Path(f"{output}.kizu-build.json").read_text())
        assert metadata["optimization_mode"] == mode, (flag, metadata)
    phi_loop = root / "phi_short_circuit_loop.kizu"
    phi_loop.write_text(
        'import std::mem;\n'
        'fn scan(buf: []u8, start: i64) -> i64 {\n'
        '    let n = mem::len(buf);\n'
        '    var j = start;\n'
        '    var depth: i64 = 1;\n'
        '    while j < n and depth > 0 {\n'
        '        if buf[j] == 47 and j + 1 < n {\n'
        '            var rj = j + 1;\n'
        '            var in_cls = false;\n'
        '            var ok = false;\n'
        '            while rj < n and buf[rj] != 10 and buf[rj] != 13 {\n'
        '                if buf[rj] == 92 and rj + 1 < n {\n'
        '                    rj = rj + 2;\n'
        '                    continue;\n'
        '                }\n'
        '                if buf[rj] == 91 {\n'
        '                    in_cls = true;\n'
        '                } else if buf[rj] == 93 {\n'
        '                    in_cls = false;\n'
        '                } else if buf[rj] == 47 and !in_cls {\n'
        '                    ok = true;\n'
        '                    break;\n'
        '                }\n'
        '                rj = rj + 1;\n'
        '            }\n'
        '            if ok {\n'
        '                j = rj + 1;\n'
        '                continue;\n'
        '            }\n'
        '        }\n'
        '        if buf[j] == 125 { depth = depth - 1; }\n'
        '        j = j + 1;\n'
        '    }\n'
        '    return j;\n'
        '}\n'
        'fn main() {\n'
        '    print(scan("abc/def/", 0));\n'
        '    print(scan("abc/d}f/}z", 0));\n'
        '    print(scan("/a\\\\/}b/}x", 0));\n'
        '    print(scan("/a[/}]b/}x", 0));\n'
        '    print(scan("/a}b\\n/}x", 0));\n'
        '    print(scan("/a}b\\r/}x", 0));\n'
        '    print(scan("x/}", 0));\n'
        '}\n',
        encoding="utf-8",
    )
    phi_expected = "8\n9\n8\n9\n3\n3\n3"
    for flags in ((), ("--opt",), ("--opt=speed",), ("--opt=size",)):
        invoke("run", *flags, phi_loop, expected=phi_expected)


def exercise_mir_dump(invoke, root):
    program = root / "mir.kizu"
    program.write_text(
        'fn add(a: i64, b: i64) -> i64 { return a + b; }\n'
        'fn main() { print(add(2, 3)); }\n', encoding="utf-8",
    )
    for flags in ((), ("--opt",), ("--opt=size",)):
        dumped = invoke("ir", "--mir", *flags, program).stdout
        assert "fn " in dumped and "  b0:" in dumped and "-> Return" in dumped, (flags, dumped)
    simd = root / "cpu_select.kizu"
    linux = ("--triple", "x86_64-unknown-linux-gnu")
    widths = {}
    for cpu in ("baseline", "x86-64-v3", "x86-64-v4"):
        dumped = invoke("ir", "--mir", "--opt", *linux, f"--cpu={cpu}", simd).stdout
        widths[cpu] = {line.split()[0] for line in dumped.splitlines() if "width=64" in line and "Packed" in line}
    assert not widths["baseline"] and not widths["x86-64-v3"] and "PackedFMAdd" in widths["x86-64-v4"], widths
    invoke("ir", "--mir", "--triple", "x86_64-w64-windows-gnu", program)
    invoke("ir", "--mir", "--triple", "aarch64-unknown-linux-gnu", "--cpu", "x86-64-v3", program,
           error="--cpu x86-64-v3 requires an x86_64 target")
    invoke("ir", "--mir", "--mir", program, error="invalid command arguments")


def exercise_cimport(kizu, invoke, root):
    header = root / ("api test.h" if os.name == "nt" else 'api "test".h')
    generated = root / "bindings.kizu"

    def run(source, status, command="cimport", args=("--report", "json")):
        header.write_bytes(source.encode())
        result = subprocess.run(
            [str(kizu), command, *args, str(header)], cwd=root, text=True,
            capture_output=True, timeout=30, env={**os.environ, "PATH": ""},
        )
        assert result.returncode == status, (source, result)
        if status in (1, 2):
            assert not result.stdout, result
        return result

    mixed = (
        "int *before(int, int p1, int match, int match_);\r\n"
        "/* ; } */ struct Bad { unsigned int flag : 1; };\r\n"
        "struct Holder { struct Bad bad; };\r\n"
        "int read_value(struct Holder);\r\n"
        "int other(int x, ..., int y);\r\n"
        "union Data { int x; }; int after(void);\r\n"
    )
    partial = run(mixed, 3)
    for command in ("cimport", "import-c-header"):
        rerun = run(mixed, 3, command)
        assert (rerun.stdout, rerun.stderr) == (partial.stdout, partial.stderr)
        text = run(mixed, 3, command, ())
        assert text.stdout == partial.stdout and "E_BITFIELD" in text.stderr
        assert "read_value -> Holder -> Bad" in text.stderr
    report = json.loads(partial.stderr)
    assert report["schema"] == 1 and report["status"] == "partial", report
    counts = report["counts"]
    assert counts == {"emitted": 2, "skipped": 5, "opaque": 0, "renamed": 2}, counts
    assert [(r["declaration"], r["original"], r["generated"]) for r in report["renames"]] == [
        ("before", "", "p12"), ("before", "match", "match_2"),
    ]
    skips = {d["name"]: d for d in report["diagnostics"] if d["action"] == "skip"}
    assert {k: d["code"] for k, d in skips.items()} == {
        "Bad": "E_BITFIELD", "Holder": "E_DEPENDENCY_LAYOUT",
        "read_value": "E_DEPENDENCY_LAYOUT", "other": "E_VARIADIC", "Data": "E_UNION",
    }, skips
    bad = skips["Bad"]
    assert bad["file"] == str(header) and bad["kind"] == "struct" and bad["severity"] == "warning"
    assert (bad["line"], bad["column"]) == (2, mixed.splitlines()[1].index(":") + 1)
    assert skips["read_value"]["dependency_chain"] == ["read_value", "Holder", "Bad"]
    assert [s["line"] for s in skips["read_value"]["related_spans"]] == [3, 2]
    assert partial.stdout == (
        'extern "c" fn after() -> i32\n'
        'extern "c" fn before(p12: i32, p1: i32, match_2: i32, match_: i32) -> ?ptr<i32>\n'
    ), partial.stdout
    generated.write_bytes(partial.stdout.encode())
    invoke("check", generated)
    invoke("lint", generated)
    invoke("lint", "--comments-only", generated)
    invoke("fmt", "--check", generated)
    for source in (
        "int ok(void); /*", 'int ok(void); char *bad = "unterminated;',
        "int ok(void); int bad([)];", "int ok(void); #if UNKNOWN\n#endif",
        "#ifndef A\n#define B\nint ok(void);\n#endif\n",
    ):
        fatal = json.loads(run(source, 1).stderr)
        assert fatal["status"] == "fatal" and fatal["counts"]["emitted"] == 0, fatal
    complete = json.loads(run("#include <api.h>\n#define X(a) a\n#define EMPTY\nint f(void);", 0).stderr)
    assert complete["status"] == "complete" and complete["counts"]["skipped"] == 0
    assert {d["code"] for d in complete["diagnostics"]} >= {"I_INCLUDE", "I_FUNCTION_MACRO", "I_EMPTY_MACRO"}
    rejected = run("int bad(widget);", 3)
    assert not rejected.stdout and json.loads(rejected.stderr)["diagnostics"][0]["code"] == "E_UNSUPPORTED_TYPE"
    for args in (
        ("--report", "text"), ("--report", "json", "--report", "json"), ("--unknown",),
        ("--preprocess",), ("--preprocess", "--preprocessed", "--target", "native"),
        ("-I", "inc"), ("-D", "FLAG"), ("--sysroot", "sdk"), ("--include", "api.h"),
        ("--preprocessed", "-I", "inc"), ("--preprocessed", "-D", "FLAG"),
        ("--preprocess", "--target", "native", "-D", "a-b"), ("--target", "native", "--target", "native"),
        ("--preprocess", "--target", "native", "--sysroot", "a", "--sysroot", "b"),
        ("--preprocessed", "--preprocessed"), ("--public", "--public"),
        ("--target", "wasm32-wasi", "--link-library", "m"),
        ("--target", "wasm32-browser", "--link-framework", "CoreFoundation"),
        ("--target", "x86_64-linux-gnu", "--link-framework", "CoreFoundation"),
        ("--link-library", "m", "--link-library", "m"),
        ("--link-framework", "A", "--link-framework", "B", "--target", "aarch64-apple-darwin"),
        ("--out", str(header)), ("--out", "one", "--out", "two"),
    ):
        run("int f(void);", 2, args=args)
    for flag in ("--link-framework", "--link-library"):
        for name in ("", "-lm", "-Wl,flag", "@file", "x/y", "x\\y", "..", "a:b", 'q"b', "q'b", "q\nb", "q\tb", "q\x7fb"):
            run("int f(void);", 2, args=("--target", "aarch64-apple-darwin", flag, name))
    for command in ("cimport", "import-c-header"):
        missing_markers = run("int f(void);", 1, command, ("--preprocessed", "--report", "json"))
        assert json.loads(missing_markers.stderr)["diagnostics"][0]["code"] == "E_SOURCE_MARKERS_REQUIRED"
        empty = json.loads(run("", 1, command, ("--preprocessed", "--report", "json")).stderr)
        issue = empty["diagnostics"][0]
        assert issue["code"] == "E_SOURCE_MARKERS_REQUIRED" and issue["start_offset"] == issue["end_offset"] == 0
        replay = run('# 1 "api.h"\nint f(void);\n', 0, command, ("--preprocessed", "--public"))
        assert replay.stdout == 'pub extern "c" fn f() -> i32\n'
        unavailable = run("int f(void);", 1, command, ("--preprocess", "--target", "native", "--report", "json"))
        assert json.loads(unavailable.stderr)["diagnostics"][0]["code"] == "E_PREPROCESS"
    for flags, option in (
        (("--preprocess",), "--target"),
        (("--preprocess", "--preprocessed"), "--preprocessed"),
        (("--link-library", "a", "--link-library", "b"), "--link-library"),
        (("--target", "native", "--target", "native"), "--target"),
    ):
        result = run("int f(void);", 2, args=("--report", "json", *flags))
        issue = json.loads(result.stderr)["diagnostics"][0]
        assert issue["code"] == "E_ARGUMENTS" and option in issue["reason"], issue
    invalid = run("", 2, args=("--unknown", "--report", "json"))
    assert json.loads(invalid.stderr)["diagnostics"][0]["code"] == "E_ARGUMENTS"
    missing = subprocess.run(
        [str(kizu), "cimport", "missing.h", "--report", "json"], cwd=root,
        capture_output=True, text=True, timeout=30,
    )
    assert missing.returncode == 1 and not missing.stdout, missing
    assert json.loads(missing.stderr)["diagnostics"][0]["code"] == "E_INPUT"
    alias = json.loads(run("typedef int Number;\nint convert(Number);", 0).stderr)
    assert (alias["renames"][0]["line"], alias["renames"][0]["column"]) == (2, 13)
    attributed = json.loads(run("struct __attribute__((packed)) P { int n; }; int use(struct P);", 3).stderr)
    assert attributed["diagnostics"][1]["dependency_chain"] == ["use", "P"]
    for target in ("unknown", "i386-linux-gnu", "x86_64-pc-windows-msvc", "metal", "aarch64-freestanding"):
        invalid = run("int f(void);", 2, args=("--target", target, "--report", "json"))
        report = json.loads(invalid.stderr)
        assert report["status"] == "fatal" and report["abi"] == "" and report["target"] == target
        assert report["diagnostics"][0]["code"] == "E_TARGET"
    run("", 2, args=("--target", "native", "--target", "wasm32-wasi"))
    win = ("--target", "x86_64-w64-windows-gnu", "--report", "json")
    mismatch = run("typedef long ssize_t; int f(ssize_t);", 1, args=win)
    assert json.loads(mismatch.stderr)["diagnostics"][0]["code"] == "E_ABI_MISMATCH"
    windows = (
        "typedef void *HANDLE; typedef unsigned short WCHAR; typedef unsigned long DWORD;\n"
        "typedef int BOOL; typedef uintptr_t ULONG_PTR; typedef BOOL (*EnumFn)(HANDLE, ULONG_PTR);\n"
        "struct Info { DWORD id; WCHAR name[32]; EnumFn fn; }; BOOL enumerate(EnumFn, ULONG_PTR);"
    )
    result = run(windows, 0, args=win)
    aliases = run(windows, 0, "import-c-header", win)
    assert (result.stdout, result.stderr) == (aliases.stdout, aliases.stderr)
    generated.write_text(result.stdout + """
fn check_info(info: Info, callback: ?extern "c" fn(?ptr<void>, usize) -> i32) -> u32 {
    let name: [32]u16 = info.name;
    let count = unsafe enumerate(callback, 1);
    return info.id + cast<u32>(name[0]) + cast<u32>(count);
}
""", encoding="utf-8")
    invoke("check", generated)
    opaque = run(
        "typedef struct Database Database; typedef struct Statement Statement;\n"
        "int close_database(Database *); int open_database(const char *, Database **);", 0,
        args=("--target", "x86_64-unknown-linux-gnu", "--report", "json"),
    )
    generated.write_text(opaque.stdout + """
fn wrong_instance(stmt: ptr<Statement>) -> i32 {
    return unsafe close_database(stmt);
}
""", encoding="utf-8")
    invoke("check", generated, error="expects ptr<Database>, got ptr<Statement>")
    generated.write_text(opaque.stdout + """
fn wrong_output(name: ptr<const i8>, out: ptr<ptr<Database>>) -> i32 {
    return unsafe open_database(name, out);
}
""", encoding="utf-8")
    invoke("check", generated, error="ptr<?ptr<Database>>")
    callback = run("typedef int (*Visitor)(int); Visitor find_visitor(void);", 0)
    generated.write_text(callback.stdout + """
fn missing_marker() -> i32 {
    let callback = unsafe find_visitor() orelse return 0;
    return callback(7);
}
""", encoding="utf-8")
    invoke("check", generated, error="C call through `callback` requires `unsafe`")
    record_callback = run("struct P { int x; }; int run(int (*)(struct P));", 0)
    report = json.loads(record_callback.stderr)
    assert any(d["code"] == "I_CALLBACK_EXPORT" and d["name"] == "run" for d in report["diagnostics"])
    for invalid_field in ("[0]u8", "[2][]u8", "[2][3]Local"):
        generated.write_text(
            'struct Local { n: i32, }\nextern "c" struct Bad { field: ' + invalid_field + ', }\n',
            encoding="utf-8",
        )
        invoke("check", generated, error="positive integer" if invalid_field == "[0]u8" else "extern struct field")
    generated.write_text('extern "c" fn bad(data: [4]u8) -> void\n', encoding="utf-8")
    invoke("check", generated, error="which C cannot receive")


def parse_cache_status(output):
    summary = {"kinds": {}}
    for line in output.splitlines():
        if line.startswith("cache dir: "):
            summary["dir"] = line[len("cache dir: "):]
        elif line.startswith("entries: "):
            summary["entries"] = int(line[len("entries: "):])
        elif line.startswith("size bytes: "):
            summary["size_bytes"] = int(line[len("size bytes: "):])
        elif line.startswith("max bytes: "):
            summary["max_bytes"] = int(line[len("max bytes: "):])
        elif ": " in line and " entries, " in line and line.endswith(" bytes"):
            kind, rest = line.split(": ", 1)
            count_part, size_part = rest.split(" entries, ", 1)
            summary["kinds"][kind] = (int(count_part), int(size_part[:-len(" bytes")]))
    return summary


def exercise_cache_accounting_and_prune(kizu, root):
    pkg = root / "cache_pkg"
    (pkg / "src" / "util").mkdir(parents=True)
    (pkg / "kizu.toml").write_text('[package]\nname = "cache_pkg"\n', encoding="utf-8")
    def util_source(multiplier, bonus):
        helpers = [f"fn step_{i}(x: i64) -> i64 {{ return x + {i + 1}; }}" for i in range(34)]
        calls = " + ".join(f"step_{i}(x)" for i in range(34))
        return "\n".join(helpers) + f"\npub fn compute(x: i64) -> i64 {{ return x * {multiplier} + {bonus} + ({calls}) % 7; }}\n"

    (pkg / "src" / "util" / "util.kizu").write_text(util_source(3, 7), encoding="utf-8")
    (pkg / "src" / "main.kizu").write_text(
        "import cache_pkg::util;\n"
        "pub fn main() { print(util::compute(5)); }\n",
        encoding="utf-8",
    )
    (pkg / "src" / "main_test.kizu").write_text(
        "import cache_pkg::util;\n"
        "import std::testing;\n"
        'test "compute works" { testing::expect(util::compute(5) > 0); }\n',
        encoding="utf-8",
    )

    cache_dir = root / "isolated_cache"
    foreign_file = cache_dir / "other-tool" / "keep.bin"
    foreign_file.parent.mkdir(parents=True)
    foreign_file.write_bytes(b"keep-foreign-tool-bytes")
    pkg_marker = cache_dir / "packages" / "0123456789abcdef" / ".kizu-verified"
    pkg_marker.parent.mkdir(parents=True)
    pkg_marker.write_text("0123456789abcdef", encoding="utf-8")
    foreign_lock = cache_dir / "foreign.lock"
    foreign_lock.write_text("locked", encoding="utf-8")
    orphan_dwarf = cache_dir / "orphan.out.dwarf"
    orphan_dwarf.write_bytes(b"orphan-dwarf-payload")

    def run_cached(*args, extra_env=None):
        env = {**os.environ, "KIZU_CACHE_DIR": str(cache_dir)}
        if extra_env:
            env.update(extra_env)
        result = subprocess.run(
            [str(kizu), *map(str, args)], cwd=root, env=env, text=True,
            capture_output=True, timeout=60,
        )
        assert result.returncode == 0, f"{args!r}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        return result

    suffix = ".exe" if os.name == "nt" else ""
    run_cached("build", "--target", "native", "--opt", "-o", root / f"cache_opt{suffix}", pkg)
    run_cached("build", "--target", "native", "-o", root / f"cache_dev{suffix}", pkg)
    run_cached("test", pkg)

    for layer in ("mod-v1", "cg-v1", "opt-v1", "test-v1"):
        layer_path = cache_dir / layer
        assert layer_path.is_dir(), f"missing layer dir {layer}"
        assert any(p.is_file() and p.name.endswith(".v1") for p in layer_path.rglob("*")), layer

    status = parse_cache_status(run_cached("cache", "status").stdout)
    for layer in ("mod-v1", "cg-v1", "opt-v1", "test-v1", "native-orphan"):
        assert layer in status["kinds"], (layer, status)
        assert status["kinds"][layer][0] >= 1 and status["kinds"][layer][1] > 0, (layer, status)

    actual_layer_bytes = 0
    actual_layer_entries = 0
    for layer in ("mod-v1", "cg-v1", "opt-v1", "test-v1"):
        for p in (cache_dir / layer).rglob("*.v1"):
            if p.is_file() and not p.name.startswith("."):
                actual_layer_entries += 1
                actual_layer_bytes += p.stat().st_size
    reported_layer_entries = sum(status["kinds"][layer][0] for layer in ("mod-v1", "cg-v1", "opt-v1", "test-v1"))
    reported_layer_bytes = sum(status["kinds"][layer][1] for layer in ("mod-v1", "cg-v1", "opt-v1", "test-v1"))
    assert reported_layer_entries == actual_layer_entries, (reported_layer_entries, actual_layer_entries)
    assert reported_layer_bytes == actual_layer_bytes, (reported_layer_bytes, actual_layer_bytes)
    assert status["size_bytes"] >= actual_layer_bytes + len(b"orphan-dwarf-payload")

    override_status = parse_cache_status(
        run_cached("cache", "status", extra_env={"KIZU_CACHE_MAX_BYTES": "12345678"}).stdout
    )
    assert override_status["max_bytes"] == 12345678, override_status
    for bad in ("0", "-5", "not-a-number"):
        fallback = parse_cache_status(
            run_cached("cache", "status", extra_env={"KIZU_CACHE_MAX_BYTES": bad}).stdout
        )
        assert fallback["max_bytes"] == status["max_bytes"], (bad, fallback)

    before_prune = parse_cache_status(run_cached("cache", "status").stdout)
    assert before_prune["entries"] > 0 and before_prune["size_bytes"] > 0, before_prune
    prune_out = run_cached("cache", "prune").stdout.strip()
    want_prune = f"cache pruned: removed {before_prune['entries']} entries, freed {before_prune['size_bytes']} bytes"
    assert prune_out == want_prune, (prune_out, want_prune)

    after_prune = parse_cache_status(run_cached("cache", "status").stdout)
    assert after_prune["entries"] == 0 and after_prune["size_bytes"] == 0 and not after_prune["kinds"], after_prune
    for layer in ("mod-v1", "cg-v1", "opt-v1", "test-v1"):
        assert not (cache_dir / layer).exists(), layer
    assert not orphan_dwarf.exists()
    assert not (cache_dir / "size-ledger.v1").exists()
    assert not (cache_dir / "ledger.lock").exists()
    assert foreign_file.read_bytes() == b"keep-foreign-tool-bytes"
    assert pkg_marker.read_text(encoding="utf-8") == "0123456789abcdef"
    assert foreign_lock.read_text(encoding="utf-8") == "locked"

    run_cached("build", "--target", "native", "--opt", "-o", root / f"cache_opt2{suffix}", pkg)
    run_cached("build", "--target", "native", "-o", root / f"cache_dev2{suffix}", pkg)
    before_evict = parse_cache_status(run_cached("cache", "status").stdout)
    tight_limit = max(1, before_evict["size_bytes"] // 2)
    (pkg / "src" / "util" / "util.kizu").write_text(util_source(4, 9), encoding="utf-8")
    run_cached(
        "build", "--target", "native", "-o", root / f"cache_tight{suffix}", pkg,
        extra_env={"KIZU_CACHE_MAX_BYTES": str(tight_limit)},
    )
    after_evict = parse_cache_status(
        run_cached("cache", "status", extra_env={"KIZU_CACHE_MAX_BYTES": str(tight_limit)}).stdout
    )
    assert after_evict["size_bytes"] <= tight_limit, (after_evict, tight_limit)
    assert after_evict["size_bytes"] < before_evict["size_bytes"], (after_evict, before_evict)
    pkg_alt = root / "cache_pkg_alt"
    (pkg_alt / "src" / "util").mkdir(parents=True)
    (pkg_alt / "kizu.toml").write_text(
        '[package]\nname = "cache_pkg_alt"\nversion = "0.1.0"\n\n[modules]\npaths = ["src"]\n',
        encoding="utf-8",
    )
    (pkg_alt / "src" / "util" / "util.kizu").write_text(util_source(5, 11), encoding="utf-8")
    (pkg_alt / "src" / "main.kizu").write_text(
        'import cache_pkg_alt::util;\npub fn main() { print(util::compute(2)); }\n',
        encoding="utf-8",
    )
    cold_pair = []
    for idx, target_pkg in enumerate((pkg, pkg_alt)):
        cold_bin = root / f"cache_cold_out_{idx}" / f"app{suffix}"
        cold_env = dict(os.environ, KIZU_CACHE_DIR=str(root / f"cache_cold_dir_{idx}"), KIZU_NO_EMBED_CACHE="1")
        cold_res = subprocess.run(
            [str(kizu), "build", "--target", "native", "--opt", "-o", str(cold_bin), str(target_pkg)],
            cwd=root, env=cold_env, text=True, capture_output=True, timeout=120,
        )
        assert cold_res.returncode == 0, cold_res.stderr
        cold_pair.append((target_pkg, cold_bin.read_bytes()))
    parallel_env = dict(os.environ, KIZU_CACHE_DIR=str(cache_dir), KIZU_CACHE_MAX_BYTES="65536", KIZU_JOBS="1")
    for round_idx in range(2):
        procs = []
        items = []
        for slot, (target_pkg, want_bytes) in enumerate(cold_pair):
            out_bin = root / f"cache_par_out_{round_idx}_{slot}" / f"app{suffix}"
            items.append((out_bin, want_bytes))
            procs.append(subprocess.Popen(
                [str(kizu), "build", "--target", "native", "--opt", "-o", str(out_bin), str(target_pkg)],
                cwd=root, env=parallel_env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ))
        for proc, (out_bin, want_bytes) in zip(procs, items):
            stdout, stderr = proc.communicate(timeout=120)
            assert proc.returncode == 0, (round_idx, stdout, stderr)
            assert out_bin.read_bytes() == want_bytes, (round_idx, out_bin)
    after_par = parse_cache_status(
        run_cached("cache", "status", extra_env={"KIZU_CACHE_MAX_BYTES": "65536"}).stdout
    )
    assert after_par["size_bytes"] <= 65536 * 2, after_par
    par_ledger_path = cache_dir / "size-ledger.v1"
    assert par_ledger_path.is_file()
    par_ledger_parts = par_ledger_path.read_text(encoding="utf-8").strip().split()
    assert len(par_ledger_parts) == 3 and par_ledger_parts[0] == "kizu-cache-size-v1", par_ledger_parts
    assert int(par_ledger_parts[1]) >= 0 and int(par_ledger_parts[2]) >= 0, par_ledger_parts
    tight_run = run_cached("run", pkg, extra_env={"KIZU_CACHE_MAX_BYTES": "65536"})
    assert tight_run.stdout.strip() == "31", tight_run.stdout
    tight_test = run_cached("test", pkg, extra_env={"KIZU_CACHE_MAX_BYTES": "65536"})
    assert "test: ok" in tight_test.stdout, tight_test.stdout
    assert not list(cache_dir.glob("artifact-*")), list(cache_dir.glob("artifact-*"))
    after_tight_exec = parse_cache_status(
        run_cached("cache", "status", extra_env={"KIZU_CACHE_MAX_BYTES": "65536"}).stdout
    )
    assert after_tight_exec["size_bytes"] <= 65536, after_tight_exec
    assert foreign_file.read_bytes() == b"keep-foreign-tool-bytes"
    assert pkg_marker.read_text(encoding="utf-8") == "0123456789abcdef"
    assert foreign_lock.read_text(encoding="utf-8") == "locked"
    run_cached("cache", "prune")
    assert not (cache_dir / "ledger.lock").exists()
    assert not (cache_dir / "size-ledger.v1").exists()
    assert parse_cache_status(run_cached("cache", "status").stdout)["entries"] == 0


def exercise(kizu, root):
    def invoke(*args, expected=None, error=None):
        result = subprocess.run(
            [str(kizu), *map(str, args)], cwd=root, text=True,
            capture_output=True, timeout=30,
        )
        detail = f"{args!r}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        if error is not None:
            assert result.returncode != 0 and error in result.stderr, detail
        else:
            assert result.returncode == 0, detail
        if expected is not None:
            assert result.stdout.strip() == expected, detail
        return result

    commands = (
        "parse", "check", "run", "test", "init", "fetch", "lsp", "fmt",
        "lint", "ir", "build", "cache", "cimport", "import-c-header", "version",
    )
    for flag in ("--help", "-h"):
        assert "usage: kizu" in invoke(flag).stderr
        for command in commands:
            assert f"usage: kizu {command}" in invoke(command, flag).stderr
            assert not list(root.iterdir()), (command, flag, list(root.iterdir()))

    check_help = invoke("check", "--help").stderr
    assert all(phrase in check_help for phrase in (
        "syntax", "types", "ownership", "borrowing", "target scalar widths",
        "32-bit usize/isize", "kizu build checks target capability availability",
        "after reachability pruning",
    )), check_help

    src = root / "src"
    src.mkdir()
    main = src / "main.kizu"
    host_arm64 = platform.machine().lower() in {"aarch64", "arm64"}
    main.write_text(
        'fn main() {\n'
        '    comptime if std::target::is_arm64() { print("arm64"); }\n'
        '    comptime if std::target::is_x86_64() { print("x86_64"); }\n'
        '}\n', encoding="utf-8",
    )
    invoke("run", "--opt", main, expected="arm64" if host_arm64 else "x86_64")
    invoke("build", "--target", "native", "--emit", "made-up", main, error="invalid native --emit")
    invoke("build", "--target", "wasm32-wasi", "--emit", "made-up", main, error="invalid wasm emit")
    invoke("build", "--target", "metal", "--emit", "wasm", main, error="invalid GPU --emit")
    invoke("build", "--target", "spirv", "--emit", "msl", main, error="invalid GPU --emit")
    for target in ("native", "wasm32-browser", "wasm32-wasi"):
        invoke("build", "--target", target, "--opt", "--opt", main, error="duplicate --opt")
    windows = ("build", "--target", "native", "--triple", "x86_64-w64-windows-gnu", "--emit", "unit-obj",
               "-o", root / "windows.o")
    invoke(*windows, "--stack-size", "0", main, error="invalid --stack-size value: 0 (expected a positive byte count)")
    invoke(*windows, "--stack-size", "8M", main, error="invalid --stack-size value: 8M")
    invoke(*windows, "--subsystem", "gui", main, error="subsystem `gui` is not one of console, windows")
    invoke(*windows, "--link-obj", error="missing value after --link-obj")
    invoke(*windows, "--subsystem", "windows", "--stack-size", "16777216", "--link-obj", root / "app.res", main)
    linux = ("build", "--target", "native", "--triple", "x86_64-unknown-linux-gnu", "--emit", "unit-obj",
             "-o", root / "linux.o")
    invoke(*linux, "--subsystem", "windows", main, error="a PE subsystem needs a Windows target")
    invoke(*linux, "--stack-size", "4096", main, error="a stack size needs a Windows target")
    invoke(*linux, "--link-obj", root / "app.res", main, error="needs a Windows target")
    for output in (root / "windows.o", root / "linux.o"):
        output.unlink(missing_ok=True)

    header = root / "api.h"
    header.write_text("int add(int left, int right);\n", encoding="utf-8")
    invoke("import-c-header", header)
    invoke("import-c-header", header, "junk", error="import-c-header takes one file")
    header.write_text(
        "#ifndef API_H\n#define API_H\n#include <stdint.h>\n"
        "#define API_VERSION 3\n#define API_MASK 0xFFu\n#define API_FLAG (1 << 4)\n"
        "#define API_MAX(a, b) ((a) > (b) ? (a) : (b))\n#define API_NAME \"api\"\n"
        "typedef int32_t status_t;\n"
        "enum level { LEVEL_LOW, LEVEL_HIGH = 4, LEVEL_TOP };\n"
        "typedef struct point { int x; int y; } point_t;\n"
        "typedef struct { double scale; const char *label; } style_t;\n"
        "struct node { struct node *next; const point_t *where; enum level level; style_t style; };\n"
        "status_t draw(const struct node *head, point_t origin);\n"
        "#endif\n",
        encoding="utf-8",
    )
    generated = root / "api.kizu"
    generated.write_text(invoke("import-c-header", header).stdout, encoding="utf-8", newline="\n")
    declarations = generated.read_text(encoding="utf-8")
    for line in (
        'extern "c" fn draw(head: ptr<const node>, origin: point) -> i32',
        'extern "c" struct node {', "    next: ?ptr<node>,", "    where: ?ptr<const point>,",
        "    level: i32,", "    style: style_t,", 'extern "c" struct style_t {',
        "pub const API_FLAG: i32 = 16;", "pub const API_MASK: u32 = 255;", "pub const LEVEL_TOP: i32 = 5;",
    ):
        assert line in declarations.splitlines(), (line, declarations)
    assert "API_MAX" not in declarations and 'pub const API_NAME: []u8 = "api";' in declarations, declarations
    invoke("check", generated)
    invoke("lint", generated)
    invoke("fmt", "--check", generated)
    header.write_text("#ifdef API_H\nint f(void);\n#endif\n", encoding="utf-8")
    invoke("import-c-header", header, error="preprocessor directives are unsupported")

    exercise_cimport(kizu, invoke, root)

    privacy = root / "std_privacy.kizu"
    private_uses = (
        ("import std;", "fn hidden(x: std::http::Phase) {}", "std::http::Phase"),
        ("import std::http;", "fn hidden(x: http::Phase) {}", "http::Phase"),
        ("import std::http;", "fn main() { print(http::Phase::Ready == http::Phase::Ready); }", "http::Phase"),
        ("import std;", "fn main() { print(std::http::Phase::Ready == std::http::Phase::Ready); }", "std::http::Phase"),
        ("import std::http::h3; import std::mem;",
         "fn main() { print(mem::size_of<h3::ClientExchange>()); }", "h3::ClientExchange"),
    )
    for imports, source, private_type in private_uses:
        privacy.write_text(f"{imports}\n{source}\n", encoding="utf-8")
        invoke("check", privacy, error=f"type `{private_type}` is private")
    privacy.write_text(
        "import std; import std::http; import std::mem;\n"
        "fn version() -> std::http::Version { return http::Version::Http11; }\n"
        "fn main() { print(mem::size_of<http::Headers>()); }\n",
        encoding="utf-8",
    )
    invoke("check", privacy)

    browser_export = 'export "browser" fn add(a: i32, b: i32) -> i32 { return a + b; }\n'
    for target, source, formats in (
        ("wasm32-browser", browser_export, ("wat", "wasm", "esm")),
        ("wasm32-wasi", "fn library() -> i32 { return 1; }\n", ("wat", "wasm")),
    ):
        library = root / "library.kizu"
        library.write_text(source, encoding="utf-8")
        invoke("check", "--target", target, library)
        for fmt in formats:
            output = root / f"missing-main-{fmt}"
            failed = invoke("build", "--target", target, "--emit", fmt, "-o", output, library,
                            error="executable requires a `main` function")
            assert "invalid generated module" not in failed.stderr and not output.exists()

    browser = root / "browser.kizu"
    browser.write_text("fn main() {}\n" + browser_export, encoding="utf-8")
    for fmt in ("wat", "wasm", "esm"):
        output = root / f"browser.{fmt}"
        invoke("build", "--target", "wasm32-browser", "--emit", fmt, "-o", output, browser)
        if fmt == "wat":
            assert output.stat().st_size > 0
            continue
        binary = output / "app.wasm" if fmt == "esm" else output
        subprocess.run(
            ["node", "-e",
             "const bytes = require('node:fs').readFileSync(process.argv[1]);"
             "const module = new WebAssembly.Module(bytes);"
             "const { add, kizu_start } = new WebAssembly.Instance(module, { kizu: { write() {} } }).exports;"
             "require('node:assert/strict').equal(kizu_start(), 0);"
             "require('node:assert/strict').equal(add(2, 3), 5);",
             str(binary)],
            check=True, cwd=root, timeout=30,
        )

    exercise_gpu_convergence(invoke, root)
    exercise_gpu_storage(invoke, root)
    exercise_gpu_data_math(invoke, root)
    exercise_main_exit_status(invoke, root)
    exercise_file_times(invoke, root)
    exercise_hostname_targets(invoke, root)
    exercise_stdio_write_errors(invoke, root)
    exercise_temp_dir_and_shutdown(invoke, root)
    exercise_current_dir_and_sleep_targets(invoke, root)
    exercise_virtual_io(invoke, root)
    exercise_shutdown_wakeup(invoke, root)
    exercise_cpu_feature_select(invoke, root)
    exercise_aarch64_freestanding(invoke, root)
    exercise_mir_dump(invoke, root)
    exercise_opt_levels(invoke, root)
    exercise_target_cpu_multiversion(invoke, root)
    exercise_cache_accounting_and_prune(kizu, root)

    invoke("fmt", src, "--write")
    invoke("fmt", "--check", src)
    invoke("fmt", src, "--check")
    invoke("lint", "--fix", src)
    invoke("lint", src, "--fix")

    suffix = ".exe" if os.name == "nt" else ""
    default = root / "target" / "native" / f"main{suffix}"
    invoke("build", "--target", "native", "-g", "--opt", main)
    assert default.is_file()
    metadata = json.loads(Path(f"{default}.kizu-build.json").read_text())
    assert metadata["optimization_mode"] == "opt" and metadata["debug_info"] is True

    width = root / "width.kizu"
    width.write_text("fn main() { let value: usize = 4294967296; print(value); }\n", encoding="utf-8")
    invoke("check", width)
    invoke("check", "--target", "wasm32-wasi", width, error="4294967296")

    tests = root / "selected.kizu"
    tests.write_text(
        'test "run selected 日本" { print("selected"); }\n'
        'test "skip this" { print("skipped test ran"); }\n', encoding="utf-8",
    )
    invoke("test", "--opt", tests, expected="selected\nskipped test ran\ntest: ok")
    invoke("test", "--opt", "--filter", "selected 日本", tests,
           expected="test: 1 matched, 1 filtered out\nselected\ntest: ok")
    invoke("test", "--filter", "missing", tests,
           expected="test: 0 matched, 2 filtered out", error="no tests matched the filter")

    dc_pkg = root / "dc_pkg"
    (dc_pkg / "src" / "sub").mkdir(parents=True)
    (dc_pkg / "src" / "other").mkdir(parents=True)
    (dc_pkg / "kizu.toml").write_text('[package]\nname = "dc_pkg"\n', encoding="utf-8")
    (dc_pkg / "src" / "main.kizu").write_text(
        'fn root_helper(x: i64) -> i64 { return x + 100; }\n'
        'fn main() -> void { let _ = root_helper(0); }\n',
        encoding="utf-8",
    )
    (dc_pkg / "src" / "main_test.kizu").write_text(
        'import std::testing;\n'
        'test "root::case" {\n'
        '    let f: fn(i64) -> i64 = root_helper;\n'
        '    testing::expect_equal<i64>(105, f(5));\n'
        '}\n',
        encoding="utf-8",
    )
    (dc_pkg / "src" / "sub" / "mod.kizu").write_text(
        'fn helper(x: i64) -> i64 { return x + 1; }\n'
        'pub fn run(x: i64) -> i64 { return helper(x); }\n',
        encoding="utf-8",
    )
    (dc_pkg / "src" / "sub" / "mod_test.kizu").write_text(
        'import std::testing;\n'
        'test "foo::bar" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(2, f(1)); }\n'
        'test "a::b::c" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(3, f(2)); }\n'
        'test "::leading" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(4, f(3)); }\n'
        'test "trailing::" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(5, f(4)); }\n'
        'test "a::::b" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(6, f(5)); }\n'
        'test "a::b" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(7, f(6)); }\n'
        'test "a__b" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(8, f(7)); }\n',
        encoding="utf-8",
    )
    (dc_pkg / "src" / "other" / "mod.kizu").write_text(
        'fn helper(x: i64) -> i64 { return x + 1000; }\n'
        'pub fn run(x: i64) -> i64 { return helper(x); }\n',
        encoding="utf-8",
    )
    (dc_pkg / "src" / "other" / "mod_test.kizu").write_text(
        'import std::testing;\n'
        'test "foo::bar" { let f: fn(i64) -> i64 = helper; testing::expect_equal<i64>(1001, f(1)); }\n',
        encoding="utf-8",
    )
    invoke("test", dc_pkg, expected="test: ok")
    invoke("test", "--opt", dc_pkg, expected="test: ok")
    invoke("test", "--opt=size", dc_pkg, expected="test: ok")
    invoke("test", "-g", dc_pkg, expected="test: ok")
    invoke("test", "--filter", "foo::bar", dc_pkg,
           expected="test: 2 matched, 7 filtered out\ntest: ok")
    invoke("test", "--filter", "::leading", dc_pkg,
           expected="test: 1 matched, 8 filtered out\ntest: ok")
    invoke("test", "--filter", "trailing::", dc_pkg,
           expected="test: 1 matched, 8 filtered out\ntest: ok")
    invoke("test", "--filter", "a::::b", dc_pkg,
           expected="test: 1 matched, 8 filtered out\ntest: ok")
    invoke("test", "--filter", "a__b", dc_pkg,
           expected="test: 1 matched, 8 filtered out\ntest: ok")

    argv_program = root / "argv.kizu"
    argv_body = (
        '    for 0..process::arg_count() |index| {\n'
        '        print(try process::arg(index));\n'
        '    }\n'
    )
    argv_program.write_text(
        'import std::process;\nfn main() -> process::Error!void {\n' + argv_body + '    return;\n}\n',
        encoding="utf-8",
    )
    child_args = [*(f"a{index}" for index in range(1, 11)), "", "two words", 'a"b', "-h", "--help", "end"]
    expected_args = "\n".join(child_args)
    invoke("run", argv_program, "--", *child_args, expected=expected_args)
    invoke("run", argv_program, "--", *child_args, expected=expected_args)

    argv_tests = root / "argv_tests.kizu"
    argv_tests.write_text('import std::process;\ntest "forward arguments" {\n' + argv_body + '    return;\n}\n', encoding="utf-8")
    invoke("test", argv_tests, "--", *child_args, expected=expected_args + "\ntest: ok")
    exercise_test_failure_clean_exit(kizu, root)
    exercise_facts(kizu, root)
    print("CLI: ok")


def exercise_test_failure_clean_exit(kizu, root):
    fail_root = root / "test_clean_exit"
    fail_root.mkdir()
    env = dict(os.environ, KIZU_JOBS="2")
    cases = (
        ("expect", 'import std::testing;\ntest "expect_case" { testing::expect(false); }\n', "expected condition to be true"),
        ("fail", 'import std::testing;\ntest "fail_case" { testing::fail("clean failure"); }\n', "clean failure"),
        ("eq_int", 'import std::testing;\ntest "eq_int_case" { testing::expect_equal<i64>(1, 2); }\n', "expected 1, got 2"),
        ("eq_bool", 'import std::testing;\ntest "eq_bool_case" { testing::expect_equal<bool>(true, false); }\n', "expected true, got false"),
        ("eq_bytes", 'import std::testing;\ntest "eq_bytes_case" { testing::expect_equal<[]u8>("left", "right"); }\n', 'expected "left", got "right"'),
        ("eq_f64", 'import std::testing;\ntest "eq_f64_case" { testing::expect_equal<f64>(1.5, 2.5); }\n', "expected 1.5, got 2.5"),
    )
    for name, source, expected_err in cases:
        file = fail_root / f"{name}.kizu"
        file.write_text(source, encoding="utf-8")
        res = subprocess.run([kizu, "test", "--no-cache", file], capture_output=True, text=True, env=env, timeout=30)
        assert res.returncode == 1, (name, res.returncode, res.stdout, res.stderr)
        assert expected_err in res.stderr, (name, res.stderr)
        assert f'note: in test "{name}_case" at ' in res.stderr, (name, res.stderr)

    standalone = fail_root / "standalone_fail.kizu"
    standalone.write_text('import std::testing;\nfn main() { testing::expect_equal<i64>(3, 4); }\n', encoding="utf-8")
    exe = fail_root / ("standalone_fail.exe" if os.name == "nt" else "standalone_fail")
    build = subprocess.run([kizu, "build", "--target", "native", "-o", exe, standalone], capture_output=True, text=True, env=env, timeout=30)
    assert build.returncode == 0, build.stderr
    ran = subprocess.run([exe], capture_output=True, text=True, timeout=10)
    assert ran.returncode == 1, (ran.returncode, ran.stdout, ran.stderr)
    assert "expected 3, got 4" in ran.stderr, ran.stderr


def exercise_facts(kizu, root):
    facts_root = root / "facts_cli"
    facts_root.mkdir()
    cache_dir = facts_root / "cache"
    env = dict(os.environ, KIZU_CACHE_DIR=str(cache_dir), KIZU_JOBS="2")

    def run_facts(*args, expect_ok=True, expect_err=None):
        result = subprocess.run(
            [str(kizu), *map(str, args)],
            cwd=facts_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        detail = f"{args!r}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        if expect_ok:
            assert result.returncode == 0, detail
        else:
            assert result.returncode != 0, detail
            if expect_err is not None:
                assert expect_err in result.stderr, detail
        return result

    prog = facts_root / "facts_prog.kizu"
    prog.write_text(
        'import std::mem;\n'
        'import std::process;\n'
        'struct Quad { a: i64, b: i64, c: i64, d: i64, }\n'
        'fn make_quad(x: i64, n: i64) -> Quad {\n'
        '    if n < -1000000 { return make_quad(x + 1, n + 1); }\n'
        '    var q = Quad { a: x + 1, b: x + 2, c: x + 3, d: x + 4 };\n'
        '    for 0..n |i| {\n'
        '        q.a = q.a + i;\n'
        '        q.b = q.b + q.a;\n'
        '        q.c = q.c + q.b;\n'
        '        q.d = q.d + q.c;\n'
        '    }\n'
        '    return q;\n'
        '}\n'
        'fn tiny(x: i64) -> i64 { return x * 3 + 5; }\n'
        'fn sum_i32(xs: []i32) -> i64 {\n'
        '    var total: i64 = 0;\n'
        '    for 0..mem::count<i32>(xs) |i| { total = total + cast<i64>(xs[i]); }\n'
        '    return total;\n'
        '}\n'
        'fn div_sum(xs: []u32, d: u32) -> u32 {\n'
        '    if d == 0 { return div_sum(xs, 1); }\n'
        '    var acc: u32 = 0;\n'
        '    for 0..mem::count<u32>(xs) |i| { acc = acc + xs[i] / d + (xs[i] + 1) / d; }\n'
        '    return acc;\n'
        '}\n'
        'fn slp_store4(var dst: []f32, src: []f32, gain: f32, bias: f32) -> void {\n'
        '    if mem::count<f32>(dst) < 4 or mem::count<f32>(src) < 4 { return; }\n'
        '    let s0 = src[0];\n'
        '    let s1 = src[1];\n'
        '    let s2 = src[2];\n'
        '    let s3 = src[3];\n'
        '    let r0 = ((s0 * gain + bias) * gain + bias) * gain + bias;\n'
        '    let r1 = ((s1 * gain + bias) * gain + bias) * gain + bias;\n'
        '    let r2 = ((s2 * gain + bias) * gain + bias) * gain + bias;\n'
        '    let r3 = ((s3 * gain + bias) * gain + bias) * gain + bias;\n'
        '    dst[0] = r0;\n'
        '    dst[1] = r1;\n'
        '    dst[2] = r2;\n'
        '    dst[3] = r3;\n'
        '}\n'
        'fn main() -> void {\n'
        '    let n = process::arg_count() + 8;\n'
        '    var a = [8]i32{ 1, 2, 3, 4, 5, 6, 7, 8 };\n'
        '    var u = [8]u32{ 11, 22, 33, 44, 55, 66, 77, 88 };\n'
        '    var fa = [8]f32{};\n'
        '    for 0..8 |i| { fa[i] = cast<f32>(i + n); }\n'
        '    var fd = [8]f32{};\n'
        '    { var fds = fd.as_mut_slice(); slp_store4(var fds, fa.as_slice(), cast<f32>(n) + 1.5, 0.25); }\n'
        '    let q = make_quad(tiny(sum_i32(a.as_slice())), n);\n'
        '    let d = cast<i64>(div_sum(u.as_slice(), cast<u32>(n)));\n'
        '    if q.a + q.d + d + cast<i64>(fd[n & 3]) == -999999 { print("z"); }\n'
        '}\n',
        encoding="utf-8",
    )

    for sub in ("plain", "facts", "warm", "none", "size", "dbg"):
        (facts_root / sub).mkdir()
    b_plain = facts_root / "plain" / "app"
    b_facts = facts_root / "facts" / "app"
    b_warm = facts_root / "warm" / "app"
    f_cold = facts_root / "opt_cold.json"
    f_warm = facts_root / "opt_warm.json"
    f_none = facts_root / "none.json"
    f_size = facts_root / "size.json"
    f_dbg = facts_root / "dbg.json"

    r1 = run_facts("build", "--target", "native", "--opt", "-o", b_plain, prog)
    r2 = run_facts("build", "--target", "native", "--opt", f"--facts={f_cold}", "-o", b_facts, prog)
    assert b_plain.read_bytes() == b_facts.read_bytes()
    assert r1.stderr == r2.stderr == ""
    run_facts("build", "--target", "native", "--opt", f"--facts={f_warm}", "-o", b_warm, prog)
    assert f_cold.read_bytes() == f_warm.read_bytes()

    run_facts("build", "--target", "native", f"--facts={f_none}", "-o", facts_root / "none" / "app", prog)
    run_facts("build", "--target", "native", "--opt=size", f"--facts={f_size}", "-o", facts_root / "size" / "app", prog)
    run_facts("build", "--target", "native", "-g", f"--facts={f_dbg}", "-o", facts_root / "dbg" / "app", prog)
    assert f_cold.read_bytes() != f_none.read_bytes()

    doc_opt = json.loads(f_cold.read_text(encoding="utf-8"))
    doc_none = json.loads(f_none.read_text(encoding="utf-8"))
    doc_size = json.loads(f_size.read_text(encoding="utf-8"))
    doc_dbg = json.loads(f_dbg.read_text(encoding="utf-8"))
    for doc, opt_name, dbg_flag, emit_name in (
        (doc_opt, "speed", False, "exe"),
        (doc_none, "none", False, "exe"),
        (doc_size, "size", False, "exe"),
        (doc_dbg, "none", True, "exe"),
    ):
        assert doc["schema"] == "kizu.optimization-facts"
        assert doc["version"] == 1
        assert doc["scope"] == "program"
        assert doc["target"]["opt"] == opt_name
        assert doc["target"]["debug"] is dbg_flag
        assert doc["target"]["emit"] == emit_name

    by_name = {fn["name"]: fn for fn in doc_opt["functions"]}
    assert by_name["make_quad"]["abi"]["eligible"] is True
    assert by_name["make_quad"]["abi"]["result"]["kind"] == "word_tuple"
    assert by_name["make_quad"]["abi"]["result"]["words"] == 4
    all_events = [ev for fn in doc_opt["functions"] for ev in fn["events"]]
    assert any(ev["pass"] == "ir.inline" and ev["outcome"] == "applied" and ev["details"].get("callee") == "tiny" for ev in all_events)
    assert any(ev["pass"] == "ir.bounds" and ev["outcome"] == "applied" and ev["details"].get("kind") == "removed" for ev in all_events)
    assert any(ev["pass"] == "ir.slp" and ev["outcome"] == "applied" and ev["details"].get("seed_kind") == "store" for ev in all_events)
    assert any(ev["pass"] == "direct.loop_vectorize" and ev["outcome"] == "applied" for ev in all_events)
    assert any(ev["pass"] == "direct.div_hoist" and ev["outcome"] == "applied" for ev in all_events)

    obj_src = facts_root / "obj_mod.kizu"
    obj_src.write_text('export "c" fn add1(x: i64) -> i64 { return x + 1; }\n', encoding="utf-8")
    if os.name != "nt":
        obj_plain = facts_root / "obj_plain.o"
        obj_facts = facts_root / "obj_facts.o"
        f_obj = facts_root / "obj.json"
        run_facts("build", "--target", "native", "--opt", "--emit", "obj", "-o", obj_plain, obj_src)
        run_facts("build", "--target", "native", "--opt", "--emit", "obj", f"--facts={f_obj}", "-o", obj_facts, obj_src)
        assert obj_plain.read_bytes() == obj_facts.read_bytes()
        doc_obj = json.loads(f_obj.read_text(encoding="utf-8"))
        assert doc_obj["target"]["emit"] == "obj"

    uobj_plain = facts_root / "uobj_plain.o"
    uobj_facts = facts_root / "uobj_facts.o"
    f_uobj = facts_root / "uobj.json"
    run_facts("build", "--target", "native", "--opt", "--emit", "unit-obj", "-o", uobj_plain, obj_src)
    run_facts("build", "--target", "native", "--opt", "--emit", "unit-obj", f"--facts={f_uobj}", "-o", uobj_facts, obj_src)
    assert uobj_plain.read_bytes() == uobj_facts.read_bytes()
    doc_uobj = json.loads(f_uobj.read_text(encoding="utf-8"))
    assert doc_uobj["target"]["emit"] == "unit-obj"

    w_plain = facts_root / "app_plain.wasm"
    w_facts = facts_root / "app_facts.wasm"
    f_wasm = facts_root / "wasm.json"
    f_wat = facts_root / "wat.json"
    run_facts("build", "--target", "wasm32-wasi", "--opt", "--emit", "wasm", "-o", w_plain, prog)
    run_facts("build", "--target", "wasm32-wasi", "--opt", "--emit", "wasm", f"--facts={f_wasm}", "-o", w_facts, prog)
    assert w_plain.read_bytes() == w_facts.read_bytes()
    doc_wasm = json.loads(f_wasm.read_text(encoding="utf-8"))
    assert doc_wasm["target"]["triple"] == "wasm32-wasi" and doc_wasm["target"]["emit"] == "wasm"
    assert any(fn["state"] == "emitted" and isinstance(fn["code_bytes"], int) and fn["code_bytes"] > 0 for fn in doc_wasm["functions"])
    run_facts("build", "--target", "wasm32-wasi", "--opt", "--emit", "wat", f"--facts={f_wat}", "-o", facts_root / "app.wat", prog)
    doc_wat = json.loads(f_wat.read_text(encoding="utf-8"))
    assert all(fn["code_bytes"] is None for fn in doc_wat["functions"] if fn["state"] == "emitted")

    bad_src = facts_root / "bad.kizu"
    bad_src.write_text('fn main() -> void { let x: i64 = "bad"; }\n', encoding="utf-8")
    keep = facts_root / "keep.json"
    keep.write_bytes(b'{"untouched": true}\n')
    run_facts("build", "--target", "native", f"--facts={keep}", "-o", facts_root / "bad_out", bad_src, expect_ok=False)
    assert keep.read_bytes() == b'{"untouched": true}\n'

    run_facts("build", "--target", "native", "--facts=", "-o", facts_root / "err1", prog, expect_ok=False, expect_err="must not be empty")
    run_facts("build", "--target", "native", "--facts=-", "-o", facts_root / "err2", prog, expect_ok=False, expect_err="stdout")
    run_facts("build", "--target", "native", "--facts=a.json", "--facts=b.json", "-o", facts_root / "err3", prog, expect_ok=False, expect_err="duplicate --facts")
    run_facts("build", "--target", "native", f"--facts={facts_root / 'err4'}", "-o", facts_root / "err4", prog, expect_ok=False, expect_err="collides with output")
    run_facts("build", "--target", "native", f"--facts={prog}", "-o", facts_root / "err5", prog, expect_ok=False, expect_err="collides with input")
    run_facts("build", "--target", "native", f"--facts={cache_dir / 'c.json'}", "-o", facts_root / "err6", prog, expect_ok=False, expect_err="collides with cache")

    blocker = facts_root / "not_a_dir"
    blocker.write_bytes(b"file\n")
    run_facts("build", "--target", "native", f"--facts={blocker / 'f.json'}", "-o", facts_root / "err7", prog, expect_ok=False, expect_err="failed to write --facts")
    assert blocker.read_bytes() == b"file\n"

    if os.name != "nt":
        ro_dir = facts_root / "ro"
        ro_dir.mkdir()
        os.chmod(ro_dir, stat.S_IRUSR | stat.S_IXUSR)
        try:
            run_facts("build", "--target", "native", f"--facts={ro_dir / 'f.json'}", "-o", facts_root / "err8", prog, expect_ok=False, expect_err="failed to write --facts")
        finally:
            os.chmod(ro_dir, stat.S_IRWXU)


if __name__ == "__main__":
    kizu = Path(sys.argv[1]).resolve()
    os.environ.setdefault("KIZU_LIB_DIR", str(Path("lib/kizu").resolve()))
    with tempfile.TemporaryDirectory(prefix="kizu-cli-") as temp:
        exercise(kizu, Path(temp))
