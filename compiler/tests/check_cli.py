import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile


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
        "lint", "ir", "build", "cache", "import-c-header", "version",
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

    header = root / "api.h"
    header.write_text("int add(int left, int right);\n", encoding="utf-8")
    invoke("import-c-header", header)
    invoke("import-c-header", header, "junk", error="import-c-header takes one file")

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

    exercise_file_times(invoke, root)
    exercise_hostname_targets(invoke, root)
    exercise_stdio_write_errors(invoke, root)
    exercise_temp_dir_and_shutdown(invoke, root)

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
    print("CLI: ok")


if __name__ == "__main__":
    kizu = Path(sys.argv[1]).resolve()
    os.environ.setdefault("KIZU_LIB_DIR", str(Path("lib/kizu").resolve()))
    with tempfile.TemporaryDirectory(prefix="kizu-cli-") as temp:
        exercise(kizu, Path(temp))
