# Kizu

<p align="center">
  <img src="docs/assets/kizu-logo.svg" alt="Kizu logo" width="180">
</p>

Kizu is an explicit, memory-safe systems programming language prototype.

The name comes from the Japanese word "kizu", meaning "wound" or "scratch".

> Do not create wounds. Do not hide wounds.

Kizu borrows some safety ideas from Rust, but it is not a Rust clone. The goal is
to explore a language that is simpler than Rust, safer than C/C++/Zig in safe
code, and less likely to grow heavy CI and build caches.

[日本語版 README](README.ja.md)

## Status

Kizu is an early prototype, and it compiles itself. The binary a release ships
is the Kizu compiler under `compiler/`, written in Kizu, and the previous
release is the seed that builds it (`scripts/seed.txt`).
`just selfhost` requires the self-built compiler to reproduce itself byte for
byte.

This repository is still experimental. Syntax and implementation details can
change while the language design is being tested.

### What runs

`kizu run` builds the same native executable `kizu build --target native`
writes, and then runs it. The only difference between the two commands is
whether the result is executed, so a program cannot behave one way under `run`
and another way under `build` -- there is one lowering, not two.
What a program is *supposed* to do is written at the end of the program itself,
not in any one execution path.

| Feature | Examples | check | run | llvm | wasm | wasm-opt | wasm-bin | browser |
| --- | ---: | :--: | :--: | :--: | :--: | :--: | :--: | :--: |
| fn / let / struct / literals (byte literals) | 57 | ✅ | ✅ | ✅ | 56/57 | 56/57 | 56/57 | 55/57 |
| arithmetic / bitwise / float | 11 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| while / break / continue / for / label | 11 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| if / match | 21 | ✅ | ✅ | ✅ | 20/21 | 20/21 | 20/21 | 18/21 |
| enum / union | 21 | ✅ | ✅ | ✅ | 20/21 | 20/21 | 20/21 | 17/21 |
| typed error union `E!T` / try / errdefer | 62 | ✅ | ✅ | ✅ | 39/62 | 39/62 | 39/62 | 36/62 |
| optional `?T` / orelse / capture | 30 | ✅ | ✅ | ✅ | 29/30 | 29/30 | 29/30 | 27/30 |
| MVS (`let` / `var` / `move`) / `with` | 75 | ✅ | ✅ | ✅ | 71/75 | 71/75 | 71/75 | 71/75 |
| `region` / `resource` | 10 | ✅ | ✅ | ✅ | 9/10 | 9/10 | 9/10 | 9/10 |
| deinit / defer | 25 | ✅ | ✅ | ✅ | 24/25 | 24/25 | 24/25 | 24/25 |
| arena / handle | 10 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| comptime / reflection | 20 | ✅ | ✅ | ✅ | 18/20 | 18/20 | 18/20 | 18/20 |
| cast / slice / stack buffer / box | 25 | ✅ | ✅ | ✅ | 23/25 | 23/25 | 23/25 | 23/25 |
| unsafe / raw pointer / extern C | 18 | ✅ | ✅ | ✅ | 2/18 | 2/18 | 2/18 | 2/18 |
| std::array | 28 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::string | 32 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::map | 17 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 16/17 |
| std::mem / allocator | 22 | ✅ | ✅ | ✅ | 21/22 | 21/22 | 21/22 | 20/22 |
| std::json | 18 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 15/18 |
| std::compress | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::sort | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::machine | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::float | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::math | 5 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::rand | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::time | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::date | 2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::fmt | 7 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::testing | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| std::fs / path / io / process | 35 | ✅ | ✅ | ✅ | 14/35 | 14/35 | 14/35 | 4/35 |
| std::net / http | 24 | ✅ | ✅ | ✅ | 4/24 | 4/24 | 4/24 | 4/24 |
| async / coro | 2 | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |
| std::thread | 3 | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |

`✅` means every example in the row passes, a fraction means only some do, and
`❌` means none do. A row counts every example that declares one of its feature
tags, so an example appears in more than one row. `run`, `wasm`,
`wasm-opt`, `wasm-bin`, and `browser` are judged on the program's output: `run`
executes the native build; `wasm` and `wasm-opt` load the default and optimized
WAT with `wasmtime`; `wasm-bin` loads the binary module there; `browser` loads
the browser binary with the JavaScript host adapter. `llvm` is judged on whether
lowering succeeded, because `run` already builds the native target from the
same text.

Every runnable example passes `check`, `run`, and `llvm`. The Wasm routes have
no lowering failure. What they refuse is a capability the target does not
have -- `std::net`, extern C, evented I/O, coroutines, threads, and on the
browser also `std::fs` and process arguments -- with an explicit
target-unsupported error. The two examples that differ in output print which
target they were built for (`else_if.kizu`, `target_os.kizu`), so they differ
by design. The browser column is broad JavaScript-engine
coverage; the real-page fixture is `tests/browser/smoke.html`.
In addition to the standalone binary, one command writes adjacent `app.wasm`
and `app.mjs` browser artifacts. Importing the module does not start the
program.

```sh
kizu build --target wasm32-browser --emit esm -o dist app.kizu
```

Tooling and verification around the language core:

- MVS parameters (`x: T` for read-only borrows, `var x: T` for mutable borrows, and `move x: T` for ownership transfer) with lexical freeze, `with` projections, scoped `region` memory, linear `resource` types, and typed error unions (`E!T`)
- typed SSA IR with an opt-in optimization pipeline
- bounded local build cache, content-addressed by what an artifact is made of
- limited C header import for extern function declarations
- machine-verified core soundness spec (`spec/core/kizu_core_v1.tla`, exhaustive plain TLA+/TLC model checking with 6 fault-injection mutants)
- the Kizu standard library in `lib/kizu/std/` and browser host runtime in
  `lib/kizu/browser/`

There is no interpreter. `kizu test` builds and runs test blocks the same way
`kizu run` builds and runs `main`, so a language feature has exactly one
implementation.

`kizu run` and `kizu test` need host `clang` and libc, the same requirement the
native build path already had. The emitted LLVM IR uses opaque pointers, so
`clang` must be 15 or newer; clang 14 rejects it with `expected type`. no-libc /
freestanding builds are part of the accepted build policy but are not
implemented.

On Windows, `kizu` itself runs natively and builds for Windows by default.
The link goes through [llvm-mingw](https://github.com/mstorsjo/llvm-mingw)'s
`x86_64-w64-mingw32-clang` instead of `clang`, so put its `bin` on PATH. A
cross build from macOS or Linux uses the same llvm-mingw with
`--triple x86_64-w64-windows-gnu`. The `.exe` uses only DLLs that ship with
Windows 10 and later. `kizu test --triple x86_64-w64-windows-gnu -o tests.exe <package>`
builds the test executable without running it, for the Windows machine to run;
it exits 0 when every test passes.

## Roadmap

The table above measures what runs. This is what is planned, in progress, or
deliberately excluded, so the two are not confused.

| Feature | State |
| --- | --- |
| threads for parallel work | **in progress.** `std::thread::Pool` runs one function over the non-overlapping chunks of a slice on several threads and returns after every chunk ran (native only). `each_lane` does the same for lanes whose elements are a fixed distance apart, such as a matrix's columns. A worker fails with a member of the set the call names, and the first failure is what the call returns. Coroutines (`std::coro`) and an evented `Io` are concurrency on one thread, not parallelism |
| GPU kernels | **in progress.** `export "gpu" fn` bodies build to Metal Shading Language with `build --target metal` and to a Vulkan SPIR-V module with `build --target spirv -o out.spv`; `gpu_export.kizu` is checked but not executed, since the conformance runners have no GPU |
| wasm beyond the current target subsets | **in progress.** Every example the Wasm routes do not run is refused as a capability the target lacks |
| raw pointer runtime operations | **check-only.** `pointer_policy.kizu` and `raw_pointer_deref.kizu` are checked but not executed |
| type alias | **not started** |
| HTTP middleware | **not started.** Middleware waits on closures. `std::http` serves and fetches HTTP/1 over plaintext TCP or TLS 1.3 (`std::tls`) |
| full generics | **not planned as such.** Explicit static arguments only, no inference, no bounds, no HKT |
| `async fn` / `await` syntax | **not adopted.** Function coloring is the cost this language does not pay |
| Rust `Send` / `Sync` traits | **not adopted.** Whatever replaces them must be one rule users can read, not a hand-written whitelist |

A feature is "implemented" here only when a conformance case runs it and checks
its output. Rules that only a checker enforces are not counted as features.

## Example

```kizu
fn main() {
    print("hello, kizu");
}
```

```sh
kizu run examples/hello.kizu
```

A test block runs the same way, without `main`:

```kizu
test "std testing assertions" {
    std::testing::expect(true);
}
```

```sh
kizu test examples/std_testing.kizu
kizu run examples/std_io_process.kizu -- input.kizu   # process args after --
```

[`examples/`](examples/README.md) holds one readable program per feature, and
`examples/negative/` one per safety rule the language refuses. Every example
ends with the case it declares -- the command to run it with and what that has
to produce -- which is what the conformance test reads.

## Getting a Binary

Prebuilt binaries are attached to
[GitHub Releases](https://github.com/kizu-lang/kizu/releases); each names its
version with `kizu version`, so an old binary identifies itself instead of
producing confusing parse errors against newer sources. Windows gets a zip
with `bin/kizu.exe`; it links through llvm-mingw, so put that on PATH as
above.

Development builds `compiler/` with the pinned seed release
(`scripts/seed.txt`) into `target/seed/stage1/bin/kizu`, and
the `just` recipes run that build, so a compiler change is one recipe away:

```sh
just run examples/hello.kizu   # rebuilds stage1, then runs the file with it
```

## Development Environment

The recommended development environment is the Nix flake. The shell includes
pre-commit, just, wasmtime, Node.js, and clang from LLVM 21.

```sh
nix develop
pre-commit install
```

`just --list` shows every recipe. The ones used most:

```sh
just verify          # just check + just selfhost
just check           # pre-commit run --all-files, the commit gate
just selfhost        # seed -> stage1: check and test compiler/, the harness, the self-rebuild
just stage1          # build compiler/ with the seed into target/seed/stage1/bin/kizu
just spec-core       # model-check spec/core/kizu_core_v1.tla and its 6 mutants with TLC
just perf            # build and cache timings
just wasi-smoke      # run the wasm examples under wasmtime
```

## CLI

- `kizu parse <file>` parses a `.kizu` source file.
- `kizu check <file-or-package>` runs type, MVS ownership, lexical freeze, region, resource, and arena checks.
- `kizu run <file-or-package>` builds a native executable and runs it.
- `kizu test <file-or-package>` runs checked top-level test blocks without invoking `main`.
- `kizu fmt [--write|-w] <file>` prints or writes the formatter's output. It settles spacing, indentation, and the trailing comma of a multi-line declaration; line breaks stay where the author put them, so a block written on one line stays on one line, one blank line between statements is kept, and a comment keeps its line and its column.
- `kizu lint <file|dir|package>...` checks comment policy: ordinary `//` comments are rejected everywhere, and `///` doc comments are allowed only as a contiguous block with no blank line directly above an external public interface outside `internal` modules.
- `kizu init [path]` scaffolds a package.
- `kizu ir [--opt] <file>` prints typed SSA IR.
- `kizu build --emit-llvm [--opt] <file>` emits LLVM IR text.
- `kizu build --target wasm32-wasi [--opt] [--emit wat] [-o <out>] <file|package>` emits WASI-compatible WAT to stdout, or to `-o` when supplied.
- `kizu build --target wasm32-wasi [--opt] --emit wasm -o <out> <file|package>` writes a binary `.wasm`; binary output never goes to the terminal implicitly.
- `kizu build --target wasm32-browser [--opt] [--emit wat] [-o <out>] <file|package>` emits browser-hosted WAT for inspection.
- `kizu build --target wasm32-browser [--opt] --emit wasm -o <out> <file|package>` writes the browser `.wasm`.
- `kizu build --target native [-g] [--backend direct|llvm] [--opt [--thinlto]] [--triple <triple>] [--cpu <cpu>] [--abi <abi>] [--libc on|off] [--runtime hosted|freestanding] [--emit exe|obj|llvm] [--linker clang] [-o <out>] <file>` links a native executable. `--thinlto` builds an `--opt` executable one unit per module, each cached as bitcode, and optimizes across them in the link with ThinLTO; it needs Apple's linker on macOS or lld on Linux, and is refused for `--emit obj` and Windows. `--backend` picks the code generator: the default is `direct` (the compiler encodes machine code and writes the object itself) on darwin-arm64, linux-amd64 and windows-amd64 and `llvm` elsewhere; `--thinlto` needs `--backend llvm` where the default is `direct`. `kizu run` and `kizu test` take `--backend` too. `-g` adds source lines and function names to native builds, runs, and tests. With `-g`, the default is `direct` on Linux and macOS x86_64 and arm64. On Windows, `-g` selects LLVM and an explicit `--backend direct -g` reports an error. Executable builds write a `.dSYM` on macOS and an adjacent `.pdb` on Windows. Linux executables contain DWARF.
- `kizu cache status` / `kizu cache prune` show and clear the local build cache.
- `kizu import-c-header <file>` converts supported C prototypes to Kizu externs.
- `kizu version` prints what the binary is.

## Project Documents

- [docs/principles.md](docs/principles.md): the design principles every decision is checked against
- [examples/](examples/README.md): readable programs per feature, and the refusals in `negative/`
- [spec/](spec/README.md): machine-verified formal specifications (plain TLA+/TLC `spec/core/kizu_core_v1.tla`, Lean, TLA+, Quint)
- [CONTRIBUTING.md](CONTRIBUTING.md): contribution policy (PRs and issues are maintainers-only; use [GitHub Discussions](https://github.com/kizu-lang/kizu/discussions) for feedback)
- [AGENTS.md](AGENTS.md): implementation rules for contributors and coding agents

## License

Kizu is licensed under the [MIT License](LICENSE).
