import argparse
from glob import glob
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from check_stdio import verify_stdio
from check_windows_link import IMAGE_FILE_MACHINE_ARM64, read_pe, verify_windows_link


REPO = Path(__file__).resolve().parents[2]


CORE_RUNTIME_SYMBOLS = {
    "kizu_arena_origin",
    "kizu_bytes_equal",
    "kizu_box_alloc",
    "kizu_box_deinit",
    "kizu_array_append",
    "kizu_array_append_bytes",
    "kizu_array_deinit",
    "kizu_array_grow",
    "kizu_array_reserve",
    "kizu_map_contains",
    "kizu_map_deinit",
    "kizu_map_get",
    "kizu_map_insert",
    "kizu_map_key_at",
    "kizu_map_len",
    "kizu_map_remove",
    "kizu_map_replace",
    "kizu_map_value_at",
    "kizu_panic_arena_empty",
    "kizu_panic_arena_full",
    "kizu_panic_arena_handle",
    "kizu_panic_array_empty",
    "kizu_panic_bounds",
    "kizu_panic_expect_equal_bool",
    "kizu_panic_expect_equal_bytes",
    "kizu_panic_expect_equal_int",
    "kizu_panic_fail",
    "kizu_panic_range",
    "kizu_panic_shift_negative",
    "kizu_panic_test_fail",
    "kizu_print_string",
    "kizu_main_error_message",
}


OS_RUNTIME_SYMBOLS = {
    "kizu_runtime_init_args",
    "kizu_test_begin",
    "kizu_test_mark",
    "std__internal__builtin__crypto_random_into",
    "std__internal__builtin__fs_create_dir",
    "std__internal__builtin__fs_exists",
    "std__internal__builtin__fs_file_lock",
    "std__internal__builtin__fs_file_sync",
    "std__internal__builtin__fs_map_close",
    "std__internal__builtin__fs_map_open",
    "std__internal__builtin__fs_map_view",
    "std__internal__builtin__fs_metadata",
    "std__internal__builtin__fs_read_dir",
    "std__internal__builtin__fs_read_file_into",
    "std__internal__builtin__fs_read_link_into",
    "std__internal__builtin__fs_real_path_into",
    "std__internal__builtin__fs_remove_dir",
    "std__internal__builtin__fs_remove_file",
    "std__internal__builtin__fs_rename",
    "std__internal__builtin__fs_set_permissions",
    "std__internal__builtin__fs_symlink",
    "std__internal__builtin__fs_temp_dir_into",
    "std__internal__builtin__fs_write_file",
    "std__internal__builtin__io_blocking",
    "std__internal__builtin__io_evented",
    "std__internal__builtin__io_failing",
    "std__internal__builtin__io_loop_close",
    "std__internal__builtin__io_loop_new",
    "std__internal__builtin__io_read_stdin_some",
    "std__internal__builtin__io_write_stderr",
    "std__internal__builtin__io_write_stdout",
    "std__internal__builtin__mem_allocator_from",
    "std__internal__builtin__mem_fixed_buffer",
    "std__internal__builtin__mem_page_allocator",
    "std__internal__builtin__process_arg",
    "std__internal__builtin__process_arg_count",
    "std__internal__builtin__process_clear_shutdown_request",
    "std__internal__builtin__process_env",
    "std__internal__builtin__process_executable_path_into",
    "std__internal__builtin__process_current_dir_into",
    "std__internal__builtin__process_hostname_into",
    "std__internal__builtin__process_install_shutdown_handler",
    "std__internal__builtin__process_monotonic_millis",
    "std__internal__builtin__process_run",
    "std__internal__builtin__process_shutdown_requested",
    "std__internal__builtin__process_pipe_read",
    "std__internal__builtin__process_pipe_write_all",
    "std__internal__builtin__process_pipe_write_some",
    "std__internal__builtin__process_unix_millis",
    "std__internal__builtin__time_sleep_millis",
    "std__internal__builtin__test_seed",
    "std__internal__builtin__test_seed_set",
}


NET_RUNTIME_SYMBOLS = {
    "std__internal__builtin__net_listen",
    "std__internal__builtin__net_local_port",
    "std__internal__builtin__net_accept",
    "std__internal__builtin__net_connect",
    "std__internal__builtin__net_read",
    "std__internal__builtin__net_write_some",
    "std__internal__builtin__net_write_all",
    "std__internal__builtin__net_shutdown_write",
    "std__internal__builtin__net_close",
    "std__internal__builtin__net_poller_new",
    "std__internal__builtin__net_poller_add",
    "std__internal__builtin__net_poller_remove",
    "std__internal__builtin__net_poller_wait",
    "std__internal__builtin__net_poller_token",
    "std__internal__builtin__net_poller_flags",
    "std__internal__builtin__net_poller_close",
    "std__internal__builtin__net_child_spawn",
    "std__internal__builtin__net_child_fd",
    "std__internal__builtin__net_child_close_fd",
    "std__internal__builtin__net_child_wait",
    "std__internal__builtin__net_child_wait_readable",
    "std__internal__builtin__net_child_kill",
    "std__internal__builtin__net_child_close",
}


RUNTIME_SUPPORT_SYMBOLS = {
    "kizu_net_errno_failure",
    "kizu_net_poll",
    "kizu_rt_alloc",
    "kizu_rt_free",
    "kizu_rt_realloc",
    "kizu_rt_write_stderr",
    "kizu_rt_write_stdout",
    "kizu_array_reserve_storage",
}


CONCURRENCY_RUNTIME_SYMBOLS = {
    "std__internal__builtin__" + name for name in (
        "coro_new", "coro_resume", "coro_suspend", "coro_finished", "coro_close",
        "task_new", "task_await", "task_cancel", "task_finished", "task_close",
        "task_set_new", "task_set_spawn", "task_set_wait_one", "task_set_running",
        "task_set_close", "thread_cpu_count", "thread_pool_new", "thread_pool_each",
        "thread_pool_each_shared", "thread_pool_each_lane", "thread_pool_each_lane_shared",
        "thread_pool_close",
    )
}

RUNTIME_EXPORTS = CORE_RUNTIME_SYMBOLS | OS_RUNTIME_SYMBOLS | NET_RUNTIME_SYMBOLS | CONCURRENCY_RUNTIME_SYMBOLS
RUNTIME_SUPPORT_SYMBOLS |= {"kizu_rt_next_arena_instance", "kizu_loop_park_io", "kizu_loop_close_tasks"}

C_COMPILERS = (
    "clang", "cc", "gcc", "x86_64-w64-mingw32-clang", "x86_64-w64-mingw32-gcc",
    "aarch64-w64-mingw32-clang", "aarch64-w64-mingw32-gcc",
)



def defined_symbols(nm, file):
    listing = subprocess.check_output([nm, "-g", "--defined-only", str(file)], text=True)
    return {line.split()[-1].lstrip("_") for line in listing.splitlines() if len(line.split()) >= 3}


def verify_data_exports(kizu, root, env):
    nm = shutil.which("llvm-nm") or shutil.which("nm")
    if nm is None:
        raise RuntimeError("llvm-nm or nm is required to inspect data exports")
    program = root / "data exports"
    subprocess.run(
        [kizu, "build", "--target", "native", "-o", str(program), str(REPO / "examples/c_export_const.kizu")],
        env=env, check=True,
    )
    listing = subprocess.check_output([nm, "-g", "--defined-only", str(program)], text=True)
    kinds = {line.split()[-1].lstrip("_"): line.split()[-2] for line in listing.splitlines() if len(line.split()) >= 3}
    for name in ("NvOptimusEnablement", "AmdPowerXpressRequestHighPerformance", "kizu_example_ratio"):
        if kinds.get(name) not in {"R", "S"}:
            raise RuntimeError(f"data export {name} is {kinds.get(name)!r} in {program}")
    print("data exports: ok")


def verify_runtime_objects(cache, windows, modes):
    nm = shutil.which("llvm-nm") or shutil.which("nm")
    if nm is None:
        raise RuntimeError("llvm-nm or nm is required to inspect the native runtime")
    required = RUNTIME_EXPORTS | RUNTIME_SUPPORT_SYMBOLS
    if windows:
        required = required | {"kizu_console_write_stream"}
    direct_objects = []
    for record in cache.glob("*.json"):
        artifact = json.loads(record.read_text(encoding="utf-8"))
        target = artifact["target"]
        if target.startswith("native-runtime-direct/"):
            direct_objects.append(cache / artifact["output"])
        elif target.startswith("native-runtime/"):
            raise RuntimeError(f"C runtime cache entry: {record.name}")
    if len(direct_objects) != modes:
        raise RuntimeError(f"expected {modes} direct runtime objects, got {len(direct_objects)}")
    for file in direct_objects:
        if missing := required - defined_symbols(nm, file):
            raise RuntimeError(f"missing direct runtime definitions in {file.name}: {sorted(missing)}")
    print(f"direct runtime: {len(RUNTIME_EXPORTS)} exports verified in {len(direct_objects)} objects")


def compiler_shims(directory, env, host):
    directory.mkdir()
    attempted = directory / "compiler-invoked"
    script = (
        "from pathlib import Path\n"
        "import sys\n"
        f"Path({str(attempted)!r}).touch()\n"
        "sys.exit('Kizu must not invoke any C compiler')\n"
    )
    if host == "Windows":
        from pip._vendor import distlib

        launcher = Path(distlib.__file__).with_name("t64.exe").read_bytes()
        archive = io.BytesIO()
        with ZipFile(archive, "w") as package:
            package.writestr("__main__.py", script)
        interpreter = '#!"' + sys.executable + '"\n'
        blocker = launcher + interpreter.encode("utf-8") + archive.getvalue()
        for driver in C_COMPILERS:
            (directory / (driver + ".exe")).write_bytes(blocker)
    else:
        for driver in C_COMPILERS:
            shim = directory / driver
            shim.write_text(f"#!{sys.executable}\n" + script, encoding="utf-8")
            shim.chmod(0o755)
    env["PATH"] = os.pathsep.join([str(directory), env["PATH"]])
    for driver in C_COMPILERS:
        shim = shutil.which(driver, path=env["PATH"])
        if shim is None or Path(shim).parent != directory:
            raise RuntimeError(f"missing C compiler blocker: {driver}")
        result = subprocess.run([shim, "--version"], env=env, capture_output=True, text=True)
        if result.returncode != 1 or "Kizu must not invoke any C compiler" not in result.stderr:
            raise RuntimeError(f"C compiler blocker failed for {driver}: {result.stderr}")
    attempted.unlink()
    return attempted


def verify_removed_backend(kizu, source, env):
    diagnostic = "invalid command arguments"
    for command in (["build", "--target", "native"], ["run"], ["test"]):
        for flag in (["--backend", "direct"], ["--thinlto"], ["--abi", "c"], ["--libc", "on"], ["--runtime", "hosted"]):
            result = subprocess.run(
                [kizu, *command, *flag, source], env=env, capture_output=True, text=True,
            )
            if result.returncode != 1 or diagnostic not in result.stderr:
                raise RuntimeError(f"unexpected result for {command} {flag}: {result.stderr}")


def verify_direct_fixture(kizu, env, root, windows, name, expected, traps):
    source = REPO / "compiler/tests/fixtures" / f"{name}.kizu"
    for label, mode in (("default", []), ("optimized", ["--opt"]), ("debug", ["-g"])):
        program = root / (f"{name}-{label}" + (".exe" if windows else ""))
        subprocess.run(
            [kizu, "build", "--target", "native", *mode, "-o", program, source],
            env=env, check=True,
        )
        normal = subprocess.run([program, "normal"], capture_output=True, text=True, check=True)
        if normal.stdout != expected:
            raise RuntimeError(f"unexpected {name} output: {normal.stdout!r}")
        for args, bounds in traps:
            trapped = subprocess.run([program, *args], capture_output=True, text=True)
            if trapped.returncode == 0 or "index out of bounds" not in trapped.stderr or bounds not in trapped.stderr:
                raise RuntimeError(f"unexpected {name} trap: {trapped.stderr!r}")



def verify_packed_call(kizu, root, host, env):
    if host == "Windows":
        architecture, cc = "WINDOWS", "x86_64-w64-mingw32-clang"
    elif platform.machine() in {"aarch64", "arm64"}:
        architecture, cc = ("DARWIN" if host == "Darwin" else "ARM"), "cc"
    elif platform.machine() == "x86_64" and host == "Linux":
        architecture, cc = "X86", "cc"
    else:
        return
    source = root / "packed.c"
    source.write_text(
        "#include <stdint.h>\n"
        "extern uint64_t packed_call_test(void);\n"
        "int main(void) { return packed_call_test() != 0; }\n",
        encoding="utf-8",
    )
    obj = root / ("packed.obj" if host == "Windows" else "packed.o")
    exe = root / ("packed.exe" if host == "Windows" else "packed")
    compiler = root / "compiler"
    compiler.mkdir()
    shutil.copy2(REPO / "compiler/kizu.toml", compiler)
    shutil.copytree(
        REPO / "compiler/src", compiler / "src",
        ignore=lambda _, files: [file for file in files
                                 if file.endswith("_test.kizu") and file != "packed_test.kizu"],
    )
    shutil.copytree(REPO / "compiler/runtime", compiler / "runtime")
    subprocess.run(
        [kizu, "test", compiler], cwd=REPO,
        env=env | {f"KIZU_PACKED_CALL_{architecture}": str(obj)}, check=True,
    )
    subprocess.run([cc, source, obj, "-o", exe], check=True)
    subprocess.run([exe], check=True)


WINDOWS_ARM64 = ["--triple", "aarch64-w64-windows-gnu"]

WINDOWS_ARM64_EXAMPLES = (
    "hello", "c_export_const", "fs_read_dir", "net_round_trip", "std_sync_channel",
    "thread_each", "coro_suspend", "std_simd", "target_os",
)


def x18_uses(objdump, file):
    listing = subprocess.check_output([objdump, "-d", str(file)], text=True)
    function, uses = None, []
    for line in listing.splitlines():
        if line.endswith(">:"):
            function = line.split("<", 1)[1][:-2]
        elif re.search(r"\b[xw]18\b", line) and function != "kizu_rt_machine_switch":
            uses.append(f"{function}: {line.strip()}")
    return uses


def verify_arm64_coff(objdump, file):
    if Path(file).read_bytes()[:2] != IMAGE_FILE_MACHINE_ARM64.to_bytes(2, "little"):
        raise RuntimeError(f"{file}: not an ARM64 COFF object")
    if uses := x18_uses(objdump, file):
        raise RuntimeError(f"{file}: x18 belongs to the Windows thread block: {uses[:5]}")


def verify_windows_arm64(kizu, root, env):
    objdump = shutil.which("llvm-objdump")
    if objdump is None:
        raise RuntimeError("llvm-objdump is required to inspect Windows ARM64 code")
    arm = root / "windows arm64"
    arm.mkdir()
    cache = arm / "cache"
    arm_env = env | {"KIZU_CACHE_DIR": str(cache)}
    for name in WINDOWS_ARM64_EXAMPLES:
        source = REPO / "examples" / f"{name}.kizu"
        for label, mode in (("default", []), ("optimized", ["--opt"]), ("debug", ["-g"])):
            program = arm / f"{name} {label}.exe"
            subprocess.run(
                [kizu, "build", "--target", "native", *WINDOWS_ARM64, *mode, "-o", program, source],
                env=arm_env, check=True,
            )
            if read_pe(program)["machine"] != IMAGE_FILE_MACHINE_ARM64:
                raise RuntimeError(f"{program}: not an ARM64 PE image")
            if label == "debug":
                symbols = subprocess.check_output(
                    ["llvm-pdbutil", "dump", "--symbols", str(program) + ".pdb"], text=True,
                )
                if "machine = arm64, Ver = Kizu" not in symbols:
                    raise RuntimeError(f"{program}.pdb: no ARM64 Kizu compile unit")
        unit = arm / f"{name}.o"
        subprocess.run(
            [kizu, "build", "--target", "native", *WINDOWS_ARM64, "--opt", "--emit", "unit-obj", "-o", unit, source],
            env=arm_env, check=True,
        )
        verify_arm64_coff(objdump, unit)
    runtimes = 0
    for record in cache.glob("*.json"):
        artifact = json.loads(record.read_text(encoding="utf-8"))
        if artifact["target"].startswith("native-runtime-direct/"):
            verify_arm64_coff(objdump, cache / artifact["output"])
            runtimes += 1
    if runtimes != 2:
        raise RuntimeError(f"expected 2 Windows ARM64 runtime objects, got {runtimes}")
    verify_windows_link(kizu, arm, env, WINDOWS_ARM64, False, IMAGE_FILE_MACHINE_ARM64)
    print(f"windows arm64: {len(WINDOWS_ARM64_EXAMPLES)} programs cross-built")


def verify(kizu, cross_windows):
    host = platform.system()
    windows = host == "Windows" or cross_windows
    target = ["--triple", "x86_64-w64-windows-gnu"] if cross_windows else []
    expected = (
        {"lld-link", "lld-link.exe"} if windows else
        {"ld"} if host == "Darwin" else {"ld", "ld.lld"}
    )
    with tempfile.TemporaryDirectory(prefix="kizu-direct-link-") as scratch:
        root = Path(scratch)
        env = os.environ | {
            "KIZU_LIB_DIR": str(REPO / "lib" / "kizu"),
            "KIZU_CACHE_DIR": str(root / "cache"),
        }
        attempted = compiler_shims(root / "block-compilers", env, host)
        source = root / "hello direct.kizu"
        source.write_text('fn main() { print("hello direct"); }\n', encoding="utf-8")
        verify_removed_backend(kizu, source, env)
        for name, mode in (("default", []), ("optimized", ["--opt"]), ("debug", ["-g"])):
            output = root / (name + " direct" + (".exe" if windows else ""))
            subprocess.run(
                [kizu, "build", "--target", "native",
                 *target, *mode, "-o", str(output), str(source)],
                env=env, check=True,
            )
            metadata = Path(str(output) + ".kizu-build.json")
            command = json.loads(metadata.read_text(encoding="utf-8"))["command"]
            linker = Path(command[0]).name
            explicit_coff = windows and linker in {"ld.lld", "ld.lld.exe"} and command[1:3] == ["-flavor", "link"]
            if linker not in expected and not explicit_coff:
                raise RuntimeError(f"unexpected direct linker: {command[0]}")
            runtime_file = "kizu_runtime.obj" if windows else "kizu_runtime.o"
            if sum(Path(arg).name == runtime_file for arg in command) != 1:
                raise RuntimeError(f"expected {runtime_file} as a platform linker input")
            if output.stat().st_size == 0:
                raise RuntimeError(f"empty executable: {output}")
            if not cross_windows:
                result = subprocess.run([output], capture_output=True, text=True, check=True)
                if result.stdout != "hello direct\n":
                    raise RuntimeError(f"unexpected output: {result.stdout!r}")
            if name == "debug" and windows:
                subprocess.run(
                    ["llvm-pdbutil", "dump", "--summary", str(output) + ".pdb"],
                    check=True, stdout=subprocess.DEVNULL,
                )
            elif name == "debug" and host == "Darwin":
                subprocess.run(["dwarfdump", "--verify", str(output) + ".dSYM"], check=True)
            elif name == "debug" and host == "Linux":
                tools = glob("/usr/bin/llvm-dwarfdump-*")
                dwarfdump = shutil.which("llvm-dwarfdump") or next(iter(sorted(tools)), None)
                if dwarfdump is None:
                    raise RuntimeError("llvm-dwarfdump is required to verify Linux debug info")
                subprocess.run([dwarfdump, "--verify", output], check=True)
        verify_runtime_objects(root / "cache", windows, 2)
        test = root / "direct_test.kizu"
        test.write_text('import std::testing;\ntest "direct" { testing::expect(true); }\n', encoding="utf-8")
        test_output = ["-o", str(root / "tests.exe")] if cross_windows else []
        subprocess.run(
            [kizu, "test", *target, *test_output, str(test)],
            env=env | {"KIZU_CACHE_DIR": str(root / "test-cache")}, check=True,
        )
        verify_runtime_objects(root / "test-cache", windows, 1)
        if not cross_windows:
            run = subprocess.run(
                [kizu, "run", str(source)], env=env | {"KIZU_CACHE_DIR": str(root / "run-cache")},
                capture_output=True, text=True, check=True,
            )
            if run.stdout != "hello direct\n":
                raise RuntimeError(f"unexpected run output: {run.stdout!r}")
            verify_runtime_objects(root / "run-cache", windows, 1)
        stdio = root / ("stdio.exe" if windows else "stdio")
        subprocess.run(
            [kizu, "build", "--target", "native", *target, "-o", str(stdio),
             str(REPO / "compiler/tests/fixtures/stdio.kizu")],
            env=env, check=True,
        )
        if not cross_windows:
            verify_stdio([str(stdio)], env)
            verify_direct_fixture(
                kizu, env, root, windows, "direct_integer_loop", "integer loop ok\n",
                ((("one", "two"), "index is 4, length is 4"),),
            )
            verify_direct_fixture(
                kizu, env, root, windows, "direct_recursive_aggregate", "recursive aggregate ok\n",
                ((("one", "two"), "index is 3, length is 3"),),
            )
            verify_direct_fixture(
                kizu, env, root, windows, "snapshot_projection", "snapshot projection ok\n",
                (((), "index is -1, length is 1"), (("one", "two"), "index is 1, length is 1")),
            )
            verify_direct_fixture(
                kizu, env, root, windows, "direct_float_literals", "float literals ok\n",
                ((("one", "two"), "index is 2, length is 2"),),
            )
            verify_direct_fixture(
                kizu, env, root, windows, "direct_float_lanes", "float lanes ok\n",
                ((("one", "two"), "index is 7, length is 7"),),
            )
            verify_direct_fixture(
                kizu, env, root, windows, "direct_packed_aggregate", "packed aggregate ok\n", (),
            )
        if windows:
            verify_windows_link(kizu, root, env, target, not cross_windows)
            if cross_windows:
                verify_windows_arm64(kizu, root, env)
        else:
            verify_data_exports(kizu, root, env)
        if attempted.exists():
            raise RuntimeError("Kizu must not invoke any C compiler")
        if not cross_windows:
            verify_packed_call(kizu, root, host, env | {"PATH": os.environ["PATH"]})
    print("direct platform linker: ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kizu", type=Path)
    parser.add_argument("--cross-windows", action="store_true")
    parser.add_argument("--packed-only", action="store_true")
    args = parser.parse_args()
    kizu = str(args.kizu.resolve())
    if args.packed_only:
        with tempfile.TemporaryDirectory(prefix="kizu-packed-") as scratch:
            verify_packed_call(kizu, Path(scratch), platform.system(), os.environ)
    else:
        verify(kizu, args.cross_windows)
