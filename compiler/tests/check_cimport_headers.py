import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "cimport"
NO_CLANG = {**os.environ, "PATH": ""}
PREPROCESS = ("--preprocess", "--target", "native")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def codes(report):
    return {item["code"] for item in report["diagnostics"]}


def require(text, *fragments):
    missing = [fragment for fragment in fragments if fragment not in text]
    assert not missing, (missing, text[:1200])


class HeaderChecks:
    def __init__(self, compiler, root):
        self.compiler = compiler
        self.root = root
        self.headers = Path("headers with spaces")
        self.package = root / "app"
        self.bindings = self.package / "src" / "bindings" / "api.kizu"
        self.bindings.parent.mkdir(parents=True)
        shutil.copytree(FIXTURES, root / self.headers)

    def run(self, *args, env=None, data=None, status=0):
        result = subprocess.run(
            [self.compiler, *args], cwd=self.root, env=env, input=data,
            capture_output=True, timeout=60,
        )
        assert result.returncode == status, (args, result.returncode, result.stderr[:2000])
        return result

    def cimport(self, *args, command="cimport", **kwargs):
        result = self.run(command, "--report", "json", *args, **kwargs)
        report = json.loads(result.stderr)
        assert report["status"] == {0: "complete", 1: "fatal", 2: "fatal", 3: "partial"}[result.returncode]
        if result.returncode in (1, 2):
            assert not result.stdout and not report["counts"]["emitted"]
        return result.stdout, report

    def validate(self, source, target="native"):
        assert source.endswith(b"\n") and not source.endswith(b"\n\n")
        assert os.fsencode(self.root) not in source
        bindings = self.root / "bindings.kizu"
        bindings.write_bytes(source)
        check_target = target if target.startswith("wasm32-") else "native"
        for flags in (("check", "--target", check_target), ("lint",), ("lint", "--comments-only"), ("fmt", "--check")):
            self.run(*flags, bindings)

    def generate(self, header, *options, flags=(), target="native", status=0, sdk=None):
        settings = ("--target", target, "--public", *options)
        sysroot = ("--sysroot", sdk) if sdk else ()
        args = ("--preprocess", *settings, *sysroot, *flags, "--", header)
        source, report = self.cimport(*args, status=status)
        quiet, repeated = self.cimport("--out", self.bindings, *args, command="import-c-header", status=status)
        assert not quiet and report == repeated and source == self.bindings.read_bytes(), header
        self.validate(source, target)
        meta = report["provenance"]
        assert meta["mode"] == "preprocess" and meta["kizu_version"] and meta["clang_version"]
        assert meta["input_sha256"] == digest((self.root / header).read_bytes())
        assert meta["output_sha256"] == digest(source)
        assert meta["sysroot"] == (str(sdk) if sdk else "")
        if sdk and (sdk / "SDKSettings.json").exists():
            assert meta["sdk_settings_sha256"] == digest((sdk / "SDKSettings.json").read_bytes())
        args = meta["arguments"]
        assert args[:6] == ["-E", "-dD", "-x", "c", "-std=c11", "--target=" + report["target"]]
        assert "-Werror=date-time" in args
        if sdk:
            assert "--sysroot=" + str(sdk) in args
        env = os.environ.copy()
        for key in ("CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "OBJC_INCLUDE_PATH", "OBJCPLUS_INCLUDE_PATH",
                    "SDKROOT", "INCLUDE", "MACOSX_DEPLOYMENT_TARGET", "CCC_OVERRIDE_OPTIONS", "DEPENDENCIES_OUTPUT",
                    "SUNPRO_DEPENDENCIES"):
            env.pop(key, None)
        expanded = subprocess.run(
            ["clang", *args], capture_output=True, cwd=self.root, env=env, check=True, timeout=60,
        ).stdout
        assert meta["preprocessed_sha256"] == digest(expanded)
        saved = self.root / "saved.i"
        saved.write_bytes(expanded)
        for path, data in ((saved, None), ("-", expanded)):
            replay, audit = self.cimport("--preprocessed", *settings, path, data=data, env=NO_CLANG, status=status)
            assert replay == source and audit["diagnostics"] == report["diagnostics"], header
            replay_meta = audit["provenance"]
            assert replay_meta["input_sha256"] == replay_meta["preprocessed_sha256"] == digest(expanded)
            assert replay_meta["mode"] == "preprocessed" and not replay_meta["arguments"]
            assert replay_meta["clang_version"] == meta["clang_version"]
        return source.decode(), report

    def link(self, body):
        package = self.package
        (package / "kizu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
        (package / "src" / "main.kizu").write_text(
            'import app::bindings;\nfn main() -> void {\n' + body + '\n    return;\n}\n', encoding="utf-8",
        )
        binary = self.root / ("probe.exe" if os.name == "nt" else "probe")
        self.run("build", "--target", "native", "-o", binary, package)
        result = subprocess.run([binary], capture_output=True, timeout=10, check=True)
        assert result.stdout.splitlines() == [b"true"] and not result.stderr, result


def check_origins(test):
    api = test.headers / "api.h"
    left = test.headers / "left"
    right = test.headers / "right"
    flags = ("-I", left, "-D", "ENABLED=1", "-I" + str(right), "-DENABLED=(1 + 1)")
    text, report = test.generate(api, flags=flags)
    assert report["provenance"]["arguments"][-5:] == [
        "-I" + str(left), "-DENABLED=1", "-I" + str(right), "-DENABLED=(1 + 1)", str(api),
    ]
    require(text, "fn draw(frame: ptr<Frame>)", "struct Frame {", "origin: Point,", "struct Point {",
            "handle: ?ptr<Handle>,", "pub unsafe struct Handle {}", "const API_VALUE: i32 = 12;")
    assert report["counts"]["emitted"] == 5 and report["counts"]["opaque"] == 1
    assert not any(name in text for name in ("left_api", "right_api", "hidden", "Other", "BASE_VALUE", "ENABLED"))
    text, _ = test.generate(api, flags=("-I", right, "-I", left, "-DENABLED=2", "-D", "ENABLED=1"))
    require(text, "fn clear()", "const API_VALUE: i32 = 20;")
    assert "draw" not in text and "struct" not in text
    text, _ = test.generate(api, "--include", test.root / right / "common.h", flags=flags)
    require(text, "fn right_api()", "const RIGHT_VALUE")
    assert "left_api" not in text and "BASE_VALUE" not in text
    text, _ = test.generate(api, "--include", left / "common.h", "--include", left / "../right/common.h", flags=flags)
    require(text, "fn left_api(", "fn right_api()", "const BASE_VALUE", "const RIGHT_VALUE")
    assert "fn hidden" not in text and "struct Other" not in text
    _, missing = test.cimport(*PREPROCESS, *flags, "--include", "common.h", api, status=1)
    assert codes(missing) == {"E_SOURCE_INCLUDE"} and missing["diagnostics"][0]["file"] == "common.h"
    data = (
        b'  # 1 "C:\\\\src dir\\\\main.h"\r\n# 1 "C:\\\\lib\\\\api.h" 1 3 4\r\n'
        b'int selected(void);\r\nint invalid(Bad);\r\n# 42 "C:/src dir/main.h" 2\r\nint bad(Unknown);\r\n'
    )
    out, report = test.cimport("--preprocessed", "--include", "C:/lib/api.h", "-", data=data, env=NO_CLANG, status=3)
    test.validate(out)
    assert out == b'extern "c" fn selected() -> i32\n'
    included, issue = report["diagnostics"]
    assert included["system_header"] and included["extern_c"] and included["file"] == "C:\\lib\\api.h"
    assert not issue["system_header"] and not issue["extern_c"]
    assert (issue["file"], issue["line"], issue["code"]) == ("C:/src dir/main.h", 42, "E_UNSUPPORTED_TYPE")
    for name in ("-dash.h", "@response.h"):
        (test.root / name).write_text("int f(void);\n", encoding="utf-8")
        _, report = test.generate(name)
        assert Path(report["provenance"]["arguments"][-1]) == test.root / name


def check_output(test):
    header = test.root / "input.h"
    output = test.root / "saved bindings.kizu"
    header.write_bytes(b"int ok(void);\n")
    source, report = test.cimport(header, env=NO_CLANG)
    assert report["provenance"]["mode"] == "direct" and not report["provenance"]["arguments"]
    test.validate(source)
    args = ("--out", output, header)
    assert test.cimport(*args, env=NO_CLANG) == (b"", report)
    assert output.read_bytes() == source
    os.utime(output, (1000000000, 1000000000))
    old = output.stat()
    assert test.cimport(*args, env=NO_CLANG) == (b"", report)
    assert (output.stat().st_ino, output.stat().st_mtime_ns) == (old.st_ino, old.st_mtime_ns)
    header.write_bytes(b"int bad(widget); int good(int value);\n")
    source, report = test.cimport(header, status=3)
    assert test.cimport(*args, status=3) == (b"", report)
    assert output.read_bytes() == source and output.stat().st_ino != old.st_ino
    test.validate(source)
    for alias in (header, test.root / "hard.h", test.root / "soft.h"):
        if alias.name == "hard.h":
            os.link(header, alias)
        if alias.name == "soft.h":
            if os.name == "nt":
                continue
            alias.symlink_to(header)
        _, error = test.cimport(header, "--out", alias, status=2)
        assert codes(error) == {"E_ARGUMENTS"} and header.read_bytes() == b"int bad(widget); int good(int value);\n"
    header.write_bytes(b"int good(void);\n")
    _, error = test.cimport(header, "--out", test.root / "absent" / "out", status=1)
    assert codes(error) == {"E_OUTPUT"} and not error["provenance"]["output_sha256"]
    ambient = test.root / "ambient"
    ambient.mkdir()
    (ambient / "ambient.h").write_bytes(b"int ambient_function(void);\n")
    search = {**os.environ, "CPATH": str(ambient), "C_INCLUDE_PATH": str(ambient), "SDKROOT": str(ambient)}
    preserved = output.stat()
    for contents, options, status, code, env in (
        (b"int bad(widget);", (), 3, "E_UNSUPPORTED_TYPE", None),
        (b"int broken(", (), 1, "E_DELIMITER", None),
        (b"int f(void);", ("--preprocessed",), 1, "E_SOURCE_MARKERS_REQUIRED", NO_CLANG),
        (b'# 1 "api.h"\nint ok(void);', ("--preprocessed", "--include", "other.h"), 1, "E_SOURCE_INCLUDE", NO_CLANG),
        (b"int f(void);", PREPROCESS, 1, "E_PREPROCESS", NO_CLANG),
        (b"#include <ambient.h>\nint f(void);\n", PREPROCESS, 1, "E_PREPROCESS", search),
        (b"const char *stamp = __DATE__;\n", PREPROCESS, 1, "E_PREPROCESS", None),
        (b"int f(void);\n", (*PREPROCESS, "-D__SIZEOF_INT__=8"), 1, "E_ABI_MISMATCH", None),
        (b"#warning diagnostic\nint f(void);\n" * 4096 + b"#error fail\n", PREPROCESS, 1, "E_PREPROCESS", None),
    ):
        header.write_bytes(contents)
        data, report = test.cimport(*options, *args, env=env, status=status)
        assert not data and code in codes(report), (code, codes(report))
        assert output.read_bytes() == source and output.stat().st_mtime_ns == preserved.st_mtime_ns
        if code == "E_PREPROCESS":
            assert not report["provenance"]["preprocessed_sha256"]


def check_targets(test):
    header = test.root / "scalar.h"
    header.write_bytes(b"typedef __WCHAR_TYPE__ wchar_t;\nlong convert(char c, wchar_t w);\n")
    for target, abi, char, wchar, long_type in (
        ("aarch64-apple-darwin", "LP64", "i8", "i32", "i64"),
        ("x86_64-apple-darwin", "LP64", "i8", "i32", "i64"),
        ("aarch64-unknown-linux-gnu", "LP64", "u8", "u32", "i64"),
        ("x86_64-unknown-linux-gnu", "LP64", "i8", "i32", "i64"),
        ("aarch64-w64-windows-gnu", "LLP64", "i8", "u16", "i32"),
        ("x86_64-w64-windows-gnu", "LLP64", "i8", "u16", "i32"),
        ("wasm32-wasi", "ILP32", "i8", "i32", "i32"),
        ("wasm32-browser", "ILP32", "i8", "i32", "i32"),
    ):
        text, report = test.generate(header, target=target)
        assert (report["target"], report["abi"]) == (target, abi)
        require(text, f"fn convert(c: {char}, w: {wchar}) -> {long_type}")


def check_fixtures(test):
    text, report = test.generate(test.headers / "sqlite.h", "--link-library", "sqlite3", status=3)
    require(text, "pub unsafe struct sqlite3 {}", "pub unsafe struct sqlite3_stmt {}", "fn sqlite3_open(",
            "fn sqlite3_close(", "fn sqlite3_exec(", 'visitor: ?extern "c" fn(', "fn sqlite3_bind_text(",
            "pub const SQLITE_OK: i32 = 0;")
    assert codes(report) == {"E_MACRO_VALUE"} and "SQLITE_TRANSIENT" not in text
    assert text.count('@link_library("sqlite3")\npub extern "c" fn ') == text.count("@link_") == 5
    text, _ = test.generate(test.headers / "posix.h", target="x86_64-unknown-linux-gnu")
    require(text, "fn read(fd: i32, buf: ptr<void>, n: usize) -> isize", "fn write(", "fn nanosleep(",
            "struct timespec {", "tv_nsec: i64,", "fn distance(begin: ptr<const i8>, end: ptr<const i8>) -> isize")
    text, _ = test.generate(test.headers / "win32.h", target="x86_64-w64-windows-gnu")
    require(text, "id: u32,", "offset: i32,", "name: [32]u16,", 'visitor: ?extern "c" fn(?ptr<void>, usize) -> i32',
            "fn create_handle(name: ptr<const u16>) -> ?ptr<void>")
    text, report = test.generate(test.headers / "sdl.h", status=3)
    require(text, "pub unsafe struct SDL_Window {}", "pub unsafe struct SDL_Event {}", "keys: [16]u8,",
            'filter: ?extern "c" fn(?ptr<void>, i32) -> void', "const SDL_PRESSED: i32 = 1;")
    assert codes(report) == {"E_UNION"} and report["counts"]["opaque"] == 2
    text, report = test.generate(test.headers / "zstd.h", status=3)
    require(text, "struct ZSTD_CCtx_s {}", "struct ZSTD_DCtx_s {}", "fn ZSTD_compress(", "fn ZSTD_decompress(",
            "const ZSTD_VERSION_NUMBER: i32 = 10500;")
    assert codes(report) == {"E_INLINE"} and "helper" not in text
    text, _ = test.generate(test.headers / "darwin.h", "--link-framework", "CoreFoundation", target="aarch64-apple-darwin")
    require(text, "fn count_items(count: u64) -> i64", 'pub extern "c" struct Size {', "width: f64,", "height: f64,")
    assert "pub width" not in text
    assert text.count('@link_framework("CoreFoundation")\npub extern "c" fn ') == text.count("@link_") == 2
    if sys.platform == "darwin":
        test.link("""    let size = bindings::Size { width: 1.0, height: 2.0 };
    let now = unsafe bindings::CFAbsoluteTimeGetCurrent();
    print(size.height > size.width and now > 0.0);""")


def check_system_headers(test):
    sdk = None
    if sys.platform == "darwin":
        sdk = Path(subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip())
    include = (sdk or Path(os.sep)) / "usr" / "include"
    sqlite, audit = test.generate(include / "sqlite3.h", "--link-library", "sqlite3", status=3, sdk=sdk)
    require(sqlite, "struct sqlite3 {}", "struct sqlite3_stmt {}", "fn sqlite3_open(", "fn sqlite3_close(",
            "fn sqlite3_exec(", "fn sqlite3_bind_text(", 'fn sqlite3_libversion_number() -> i32')
    assert any(d["name"] == "SQLITE_TRANSIENT" and d["code"] == "E_MACRO_VALUE" for d in audit["diagnostics"])
    assert "SQLITE_TRANSIENT" not in sqlite
    test.link("""    var words = [1]usize{};
    let buffer = words.as_mut_slice();
    let output = unsafe cast<ptr<?ptr<bindings::sqlite3>>>(mut_ptr_of(buffer));
    let name = unsafe cast<ptr<const i8>>(c":memory:");
    let status = unsafe bindings::sqlite3_open(name, output);
    let db = unsafe ptr_read(output) orelse return;
    let closed = unsafe bindings::sqlite3_close(db);
    print(status == bindings::SQLITE_OK and closed == bindings::SQLITE_OK);""")
    unistd, _ = test.generate(include / "unistd.h", status=3, sdk=sdk)
    require(unistd, "fn read(", "fn write(", "usize) -> isize")
    extra = ("--include", include / "_time.h") if (include / "_time.h").is_file() else ()
    clock, _ = test.generate(include / "time.h", *extra, status=3, sdk=sdk)
    require(clock, "fn time(", "struct timespec {", "fn nanosleep(")
    zstd = include / "zstd.h"
    if not zstd.is_file() and shutil.which("zstd"):
        zstd = Path(shutil.which("zstd")).parent.parent / "include" / "zstd.h"
    compressed, _ = test.generate(zstd, status=3, sdk=sdk)
    require(compressed, "struct ZSTD_CCtx_s {}", "struct ZSTD_DCtx_s {}", "fn ZSTD_createCCtx(",
            "fn ZSTD_createDCtx(", "fn ZSTD_compress(", "fn ZSTD_decompress(", "const ZSTD_VERSION_NUMBER:")


def main():
    compiler = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="kizu headers ") as directory:
        test = HeaderChecks(compiler, Path(directory).resolve())
        check_origins(test)
        check_output(test)
        check_targets(test)
        check_fixtures(test)
        check_system_headers(test)
    print("C import headers: ok")


if __name__ == "__main__":
    main()
