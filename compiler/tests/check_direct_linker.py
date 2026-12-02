import argparse
from glob import glob
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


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
    "std__internal__builtin__fs_metadata",
    "std__internal__builtin__fs_read_dir",
    "std__internal__builtin__fs_read_file_into",
    "std__internal__builtin__fs_real_path_into",
    "std__internal__builtin__fs_remove_dir",
    "std__internal__builtin__fs_remove_file",
    "std__internal__builtin__fs_rename",
    "std__internal__builtin__fs_write_file",
    "std__internal__builtin__io_blocking",
    "std__internal__builtin__io_evented",
    "std__internal__builtin__io_failing",
    "std__internal__builtin__io_loop_close",
    "std__internal__builtin__io_loop_new",
    "std__internal__builtin__io_read_stdin_into",
    "std__internal__builtin__io_write_stderr",
    "std__internal__builtin__io_write_stdout",
    "std__internal__builtin__mem_allocator_from",
    "std__internal__builtin__mem_fixed_buffer",
    "std__internal__builtin__mem_page_allocator",
    "std__internal__builtin__process_arg",
    "std__internal__builtin__process_arg_count",
    "std__internal__builtin__process_env",
    "std__internal__builtin__process_executable_path_into",
    "std__internal__builtin__process_monotonic_millis",
    "std__internal__builtin__process_spawn_output8",
    "std__internal__builtin__process_spawn_wait8",
    "std__internal__builtin__process_unix_millis",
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


MIGRATED_RUNTIME_SYMBOLS = CORE_RUNTIME_SYMBOLS | OS_RUNTIME_SYMBOLS | NET_RUNTIME_SYMBOLS | RUNTIME_SUPPORT_SYMBOLS


def defined_symbols(nm, file):
    listing = subprocess.check_output([nm, "-g", "--defined-only", str(file)], text=True)
    return {line.split()[-1].lstrip("_") for line in listing.splitlines() if len(line.split()) >= 3}


def verify_runtime_objects(cache):
    nm = shutil.which("llvm-nm") or shutil.which("nm")
    if nm is None:
        raise RuntimeError("llvm-nm or nm is required to inspect the native runtime")
    direct_objects = []
    c_objects = []
    for record in cache.glob("*.json"):
        artifact = json.loads(record.read_text(encoding="utf-8"))
        if artifact["target"].startswith("native-runtime-direct/"):
            direct_objects.append(cache / artifact["output"])
        elif artifact["target"].startswith("native-runtime/"):
            c_objects.append(cache / artifact["output"])
    if len(direct_objects) != 2 or len(c_objects) != 2:
        raise RuntimeError("expected one direct and one C runtime cache entry per optimization mode")
    direct_symbols = set()
    for file in direct_objects:
        symbols = defined_symbols(nm, file)
        direct_symbols.update(symbols)
        if missing := MIGRATED_RUNTIME_SYMBOLS - symbols:
            raise RuntimeError(f"missing direct runtime definitions in {file.name}: {sorted(missing)}")
    for file in c_objects:
        if duplicates := direct_symbols & defined_symbols(nm, file):
            raise RuntimeError(f"duplicate C runtime definitions in {file.name}: {sorted(duplicates)}")
    print(f"direct runtime: {len(CORE_RUNTIME_SYMBOLS | OS_RUNTIME_SYMBOLS | NET_RUNTIME_SYMBOLS)} runtime exports and {len(RUNTIME_SUPPORT_SYMBOLS)} support symbols verified in both optimization modes")


def restrict_clang(driver, directory, env):
    real = shutil.which(driver)
    if real is None:
        raise RuntimeError(f"{driver} is required to compile the native runtime")
    shim = directory / driver
    shim.write_text(
        f"#!{sys.executable}\n"
        "import os, shlex, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "if args != ['--version']:\n"
        "    if len(args) == 1 and args[0].startswith('@'):\n"
        "        words = shlex.split(Path(args[0][1:]).read_text())\n"
        "    else:\n"
        "        words = args\n"
        "    if '-c' not in words or not any(Path(w).name == 'runtime.c' for w in words):\n"
        "        sys.exit('direct backend passed a non-runtime command to clang')\n"
        f"os.execv({real!r}, [{real!r}, *args])\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    env["PATH"] = os.pathsep.join([str(directory), env["PATH"]])


def verify_removed_backend(kizu, source, env):
    diagnostic = "the LLVM backend was removed; Kizu uses the native direct backend"
    for command in (["build", "--target", "native"], ["run"], ["test"]):
        for flag in (["--backend", "llvm"], ["--thinlto"]):
            result = subprocess.run(
                [kizu, *command, *flag, source], env=env, capture_output=True, text=True,
            )
            if result.returncode != 1 or diagnostic not in result.stderr:
                raise RuntimeError(f"unexpected result for {command} {flag}: {result.stderr}")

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
        if host != "Windows":
            restrict_clang("x86_64-w64-mingw32-clang" if windows else "clang", root, env)
        source = root / "hello direct.kizu"
        source.write_text('fn main() { print("hello direct"); }\n', encoding="utf-8")
        verify_removed_backend(kizu, source, env)
        for name, mode in (("default", []), ("optimized", ["--backend", "direct", "--opt"]), ("debug", ["-g"])):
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
        verify_runtime_objects(root / "cache")
    print("direct platform linker: ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kizu", type=Path)
    parser.add_argument("--cross-windows", action="store_true")
    args = parser.parse_args()
    verify(str(args.kizu.resolve()), args.cross_windows)
