import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def package(root, name, **dependencies):
    text = f'[package]\nname = "{name}"\n'
    for dependency, path in dependencies.items():
        text += f'\n[dependencies.{dependency}]\npath = "{path}"\n'
    write(root / "kizu.toml", text)


def exercise(kizu, root, std_parent):
    lib = root / "lib"
    lib.mkdir()
    (lib / "std").symlink_to(std_parent / "std", target_is_directory=True)
    acl, extra, app = lib / "acl", root / "extra", root / "app"
    package(acl, "acl", leaf="../leaf")
    package(lib / "leaf", "leaf")
    package(extra, "extra", leaf="../lib/leaf_alias")
    (lib / "leaf_alias").symlink_to(lib / "leaf", target_is_directory=True)
    package(app, "app", acl=acl, extra="../extra")
    write(lib / "leaf/src/value.kizu", "pub fn value() -> i64 { return 41; }\n")
    write(acl / "src/internal/value.kizu", "pub fn value() -> i64 { return 1; }\n")
    write(acl / "src/dsu/main.kizu", """import acl::internal;
import leaf;
pub fn value() -> i64 { return leaf::value() + internal::value(); }
test "external inline test" { print("external test ran"); }
""")
    write(acl / "src/dsu/broken_test.kizu", "this is invalid syntax")
    write(acl / "src/unused/broken.kizu", "this is invalid syntax")
    write(extra / "src/value.kizu", "import leaf;\npub fn value() -> i64 { return leaf::value(); }\n")
    write(lib / "broken/kizu.toml", "this is invalid manifest syntax")
    write(app / "src/main.kizu", """import acl::dsu;
import extra;
fn main() { print(dsu::value() + extra::value()); }
""")
    write(app / "src/main_test.kizu", """
import acl::dsu;
import std::testing;
test "root test" { testing::expect(dsu::value() == 42); }
""")
    source = root / "main.kizu"
    write(source, "import acl::dsu;\nfn main() { print(dsu::value()); }\n")
    cache = root / "cache"
    env = {**os.environ, "KIZU_LIB_DIR": str(std_parent), "KIZU_CACHE_DIR": str(cache)}
    lazy_env = {**env, "KIZU_LIB_DIR": str(lib)}
    judge_env = {**lazy_env, "TMPDIR": str(root / "no-temporary-directory")}

    def invoke(*args, mode=env, output=None, error=None):
        result = subprocess.run(
            [str(kizu), *map(str, args)], cwd=root, env=mode,
            capture_output=True, text=True, timeout=30,
        )
        detail = f"{args!r}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        if error is not None:
            assert result.returncode != 0 and error in result.stderr, detail
        else:
            assert result.returncode == 0, detail
            if output is not None:
                assert result.stdout.strip() == output, detail
        return result

    def executable(path, expected):
        result = subprocess.run([path], check=True, capture_output=True, text=True, timeout=30)
        assert result.stdout.strip() == expected, result.stdout

    invoke("run", app, output="83")
    invoke("test", app, output="test: ok")
    invoke("check", "--package", acl, "--package", extra, app)
    invoke("lint", "--package", acl, source)
    invoke("fmt", "--package", acl, source)
    for command in ("check", "lint", "fmt"):
        invoke(command, "--package", root / "missing", source, error="cannot resolve package directory")
    invoke("check", source, error="missing import `acl::dsu`")
    invoke("check", source, mode=lazy_env, error="missing import `acl::dsu`")
    invoke("check", "--lib-dir", lib, source, error="missing import `acl::dsu`")

    alternative = root / "alternative_leaf"
    package(alternative, "leaf")
    write(alternative / "src/value.kizu", "pub fn value() -> i64 { return 7; }\n")
    package(extra, "extra", leaf="../alternative_leaf")
    invoke("check", app, error="pin leaf in the root kizu.toml under [dependencies.leaf]")
    package(app, "app", acl=acl, extra="../extra", leaf="../alternative_leaf")
    invoke("run", "--opt", app, output="15")
    package(extra, "extra", leaf="../lib/leaf_alias")
    package(app, "app", acl=acl, extra="../extra")

    protected = [acl, *acl.rglob("*")]
    before = {entry: entry.stat().st_mode for entry in protected}
    try:
        for entry in reversed(protected):
            entry.chmod(entry.stat().st_mode & ~0o222)
        for options, mode in [
            (("--package", acl), {**judge_env, "KIZU_LIB_DIR": str(std_parent)}),
            (("--lib-dir", lib, "--package", acl), env),
        ]:
            exe = root / "main"
            invoke("check", *options, source, mode=mode)
            invoke("run", *options, source, mode=mode, output="42")
            invoke("build", "--target", "native", "--opt", *options, source, "-o", exe, mode=mode)
            executable(exe, "42")
        assert set(protected) == {acl, *acl.rglob("*")}
    finally:
        for entry, permissions in before.items():
            entry.chmod(permissions)

    exe = root / "main"
    invoke("build", "--target", "native", "--opt", "--package", acl, source, "-o", exe, mode=lazy_env)
    write(lib / "leaf/src/value.kizu", "pub fn value() -> i64 { return 49; }\n")
    invoke("build", "--target", "native", "--opt", "--package", acl, source, "-o", exe, mode=lazy_env)
    executable(exe, "50")
    invoke("run", "--package", acl, source, mode=lazy_env, output="50")

    other = root / "other_acl"
    package(other, "acl")
    write(other / "src/dsu/main.kizu", "pub fn value() -> i64 { return 7; }\n")
    for selected, value in [(acl, "50"), (other, "7")]:
        invoke("build", "--target", "native", "--package", selected, source, "-o", exe)
        executable(exe, value)
    invoke("check", "--package", acl, "--package", other, source,
           error="conflicting directories for package `acl`")
    invoke("check", "--package", lib / "std", source, error="name `std` is reserved")

    alias = root / "selected"
    alias.symlink_to(acl, target_is_directory=True)
    invoke("build", "--target", "native", "--package", alias, source, "-o", exe)
    executable(exe, "50")
    alias.unlink()
    alias.symlink_to(other, target_is_directory=True)
    invoke("build", "--target", "native", "--package", alias, source, "-o", exe)
    executable(exe, "7")

    write(acl / "src/methods/model.kizu", """import std::string;
pub struct Value { pub count: i64 }
fn (self: Value) hidden() -> i64 { return self.count; }
pub enum Tag { A }
fn (self: Tag) hidden() -> i64 { return 1; }
pub union Choice { A(i64) }
fn (self: Choice) hidden() -> i64 { return 1; }
pub type Port = i64 where 1..;
fn (self: Port) hidden() -> i64 { return self.get(); }
pub struct Item<T> { pub value: T }
fn (self: Item<T>) hidden<T>() -> T { return self.value; }
pub struct Owned { pub value: string::String }
fn (move self: Owned) deinit(allocator: Allocator) -> void {
    self.value.deinit(allocator);
}
""")
    for name, type_name, call in [
        ("hidden", "Value", "value.hidden()"),
        ("hidden", "Tag", "value.hidden()"),
        ("hidden", "Choice", "value.hidden()"),
        ("hidden", "Port", "value.hidden()"),
        ("hidden", "Item<i64>", "value.hidden()"),
        ("hidden", "Item<i64>", "value.hidden<i64>()"),
        ("deinit", "Owned", "defer value.deinit(allocator)"),
    ]:
        write(source, f"""import acl::methods;
fn probe(value: methods::{type_name}, allocator: Allocator) {{ {call}; }}
""")
        owner = type_name.split("<", 1)[0]
        invoke("check", "--package", acl, source,
               error=f"method `{name}` on `acl::methods::{owner}` is private")

    write(source, """import acl::methods;
import std::array;
fn probe(move values: array::Array<methods::Owned>, allocator: Allocator) {
    values.deinit(allocator);
}
""")
    invoke("check", "--package", acl, source,
           error="method `deinit` on `acl::methods::Owned` is private")

    write(source, """import acl::methods;
import std::mem;
fn probe(move value: methods::Owned, allocator: Allocator) -> mem::Error!void {
    let boxed = try mem::box<methods::Owned>(allocator, move value);
    unsafe mem::leak<mem::Box<methods::Owned>>(move boxed);
}
""")
    invoke("check", "--package", acl, source,
           error="method `deinit` on `acl::methods::Owned` is private")

    write(acl / "src/internal/value.kizu", """pub struct Value { pub number: i64 }
pub fn (self: Value) number() -> i64 { return self.number; }
pub fn value() -> i64 { return Value { number: 1 }.number(); }
""")
    write(acl / "src/methods/api.kizu", """import acl::internal;
pub fn (self: Value) leak(value: internal::Value) -> void {}
""")
    write(source, """import acl::methods;
fn main() { let value = methods::Value { count: 1 }; }
""")
    invoke("check", "--package", acl, source, error="exposes private type `acl::internal::Value`")
    write(acl / "src/methods/api.kizu", """struct Hidden {}
pub fn (self: Value) leak() -> Hidden { return Hidden {}; }
""")
    invoke("check", "--package", acl, source, error="exposes private type `acl::methods::Hidden`")
    (acl / "src/methods/api.kizu").unlink()

    write(source, "import acl::internal;\nfn main() { print(internal::value()); }\n")
    invoke("check", "--package", acl, source, error="is internal to `acl`")
    write(app / "src/main.kizu", source.read_text())
    invoke("check", app, error="is internal to `acl`")

    write(extra / "src/value.kizu", source.read_text().replace("fn main()", "pub fn value()"))
    write(source, "import extra;\nfn main() { extra::value(); }\n")
    invoke("check", "--package", acl, "--package", extra, source, error="is internal to `acl`")

    package(app, "app", acl="../extra")
    invoke("check", app, error="expected `acl`, found `extra`")
    package(extra, "extra", acl="../lib/acl")
    package(acl, "acl", extra="../../extra")
    invoke("check", "--package", acl, source, error="acl -> extra -> acl")
    package(acl, "acl")
    write(root / "private.txt", "outside")
    write(acl / "src/dsu/main.kizu",
          'pub fn value() -> []u8 { return @embed_file("../../private.txt"); }\n')
    write(source, "import acl::dsu;\nfn main() { print(dsu::value()); }\n")
    invoke("check", "--package", acl, source, error="outside its package")
    (acl / "escape.txt").symlink_to(root / "private.txt")
    write(acl / "src/dsu/main.kizu",
          'pub fn value() -> []u8 { return @embed_file("escape.txt"); }\n')
    invoke("check", "--package", acl, source, error="outside its package")
    write(acl / "inside.txt", "inside")
    write(acl / "src/dsu/main.kizu",
          'pub fn value() -> []u8 { return @embed_file("inside.txt"); }\n')
    invoke("run", "--package", acl, source, output="inside")
    native = root / "linked"
    package(native, "linked", native_leaf="../native_leaf")
    native_leaf = root / "native_leaf"
    package(native_leaf, "native_leaf")
    host = {"darwin": "darwin", "linux": "linux"}[sys.platform]
    with (native_leaf / "kizu.toml").open("a") as manifest:
        manifest.write(f'\n[native.{host}]\nlibrary_search = ["vendor"]\n')
    write(native_leaf / "vendor/value.c", "long long local_package_value(void) { return 76; }\n")
    vendor = native_leaf / "vendor"
    subprocess.run(["cc", "-c", "value.c", "-o", "value.o"], cwd=vendor, check=True)
    subprocess.run(["ar", "rcs", "liblocal_package_fixture.a", "value.o"], cwd=vendor, check=True)
    write(native_leaf / "src/value.kizu", """@link_library("local_package_fixture")
extern "c" fn local_package_value() -> i64
pub fn value() -> i64 { return unsafe local_package_value(); }
""")
    write(native / "src/value.kizu",
          "import native_leaf;\npub fn value() -> i64 { return native_leaf::value(); }\n")
    write(source, "import linked;\nfn main() { print(linked::value()); }\n")
    invoke("run", "--package", native, source, output="76")
    print("local packages: ok")


if __name__ == "__main__":
    std_parent = Path(os.environ.get("KIZU_LIB_DIR", "lib/kizu")).resolve()
    kizu = Path(shutil.which(sys.argv[1]) or sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="kizu-local-packages-") as temp:
        exercise(kizu, Path(temp), std_parent)
