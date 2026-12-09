import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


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
    child_args = [*(f"a{index}" for index in range(1, 11)), "", "two words", 'a"b', "end"]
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
