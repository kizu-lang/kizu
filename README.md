# Kizu

<p align="center">
  <img src="docs/assets/kizu-logo.svg" alt="Kizu logo" width="180">
</p>

Kizu is an explicit, memory-safe systems programming language.

The name comes from the Japanese word *kizu*, meaning “wound” or “scratch”.

> Do not create wounds. Do not hide wounds.

[日本語版 README](README.ja.md)

- **Self-hosted compiler.** The compiler in [`compiler/`](compiler/) emits x86-64 and ARM64 machine code directly, without an LLVM backend or C compiler. It also targets WebAssembly and emits GPU kernels for Metal and SPIR-V. Native builds call the platform linker directly. One ~7–9 MB binary includes the compiler, `fmt`, `lint`, `lsp`, and `test`. Release archives are ~3 MB compressed.
- **Explicit safety.** MVS parameters spell out read-only borrowing (`x: T`), mutable borrowing (`var x: T`), and ownership transfer (`move x: T`). Kizu also has lexical freeze, `with` projections, scoped `region` memory, linear `resource` types, typed error unions (`E!T`), and optionals (`?T`). TLC checks soundness in the [core TLA+ model](spec/core/kizu_core_v1.tla).
- **Fast native binaries and a bounded cache.** The direct backend has an opt-in typed SSA optimizer. The local build cache is bounded and content-addressed. See the [live deterministic benchmarks](https://kizu-lang.github.io/bench/).
- **Pure-Kizu standard library.** `std::tls` implements TLS 1.3 with no external crypto dependencies. It defaults to the [RFC 10024](https://www.rfc-editor.org/info/rfc10024/) hybrid group `X25519MLKEM768` and offers `X25519` in the same handshake for a 1-RTT fallback. `std::crypto` includes SHA-3/SHAKE, ML-KEM, ML-DSA, and SHAKE-based SLH-DSA. `std::io` provides the zero-copy `Scanner` and buffered `StdinReader` and `StdoutWriter`.

**Status.** Kizu is experimental (0.x) and its syntax and internals may evolve. `just selfhost` bootstraps from the release pinned in [`scripts/seed.txt`](scripts/seed.txt) and checks that the resulting stage2 compiler rebuilds itself byte for byte.

## Quick example

`examples/hello.kizu`

```kizu
fn main() {
    print("hello, kizu");
}
```

A test block using `std::testing`, adapted from `examples/std_testing.kizu`.

```kizu
import std::testing;

test "std testing assertions" {
    testing::expect_equal<i64>(3, 1 + 2);
}
```

```sh
kizu run examples/hello.kizu
kizu test examples/std_testing.kizu
```

Browse [`examples/`](examples/README.md) for runnable programs and [`examples/negative/`](examples/negative/) for programs the compiler rejects.

[Competitive programming cookbook](examples/competitive/README.md) has nine standalone stdin-to-stdout programs.

## Targets and standard library

| Target | Output |
| --- | --- |
| Native | Release builds for `linux-amd64`, `linux-arm64`, `darwin-arm64`, and `windows-amd64`. Links with `ld` on macOS, `ld.lld` or `ld` on Linux, and llvm-mingw for Windows COFF. `--emit unit-obj` emits an object without invoking a linker. |
| WebAssembly | `wasm32-wasi` for WASI. `wasm32-browser --emit esm` emits a browser module and its JavaScript loader. |
| GPU | `--target metal` emits Metal Shading Language. `--target spirv` emits a Vulkan SPIR-V module. |

The [standard library](lib/kizu/std/) includes `std::http`, `std::tls`, `std::crypto`, `std::json`, `std::compress`, `std::io`, and collections such as `std::array` and `std::map`.

## Getting a binary and developing

Download a prebuilt archive from [GitHub Releases](https://github.com/kizu-lang/kizu/releases). On Windows, add [llvm-mingw](https://github.com/mstorsjo/llvm-mingw)'s `bin` directory to `PATH` for linking.

```sh
nix develop
pre-commit install
just run examples/hello.kizu  # Build stage1 and run the example
just check                   # Run the commit checks
just selfhost                # Run the full bootstrap checks
just spec-core               # Check the core model with TLC
just --list                  # List available recipes
```

## CLI

| Command | Purpose |
| --- | --- |
| `kizu run` | Build and run a native executable. |
| `kizu test` | Build and run top-level test blocks. |
| `kizu check` | Check types, ownership, and borrows. |
| `kizu build` | Emit native, WebAssembly, or GPU artifacts. |
| `kizu fmt` | Format or check source formatting. |
| `kizu lint` | Check source comment rules. |
| `kizu lsp` | Start the language server. |
| `kizu init` | Scaffold a package. |
| `kizu fetch` | Fetch and pin remote package dependencies. |
| `kizu cache status` / `kizu cache prune` | Inspect or clear the local build cache. |
| `kizu version` | Print the compiler version. |

See `kizu --help` for command usage and flags.

Declare imported packages in `kizu.toml` or supply them explicitly with `--package`.
A `[dependencies.name]` entry in the root manifest selects that dependency throughout
the graph. Add a root entry to resolve conflicting transitive dependencies.
`kizu fetch` verifies an existing SHA-256 pin or adds one after verifying the
downloaded package.

## Design boundaries and project docs

Kizu leaves three mechanisms out of its design.

- `async fn` / `await` function coloring
- Rust-style `Send` / `Sync` traits
- Implicit allocation and runtime work hidden from the source

- [Design principles](docs/principles.md)
- [Runnable examples](examples/README.md)
- [Formal models and verification](spec/README.md)
- [Contributing](CONTRIBUTING.md). Maintainers open PRs and issues. Everyone can post in [GitHub Discussions](https://github.com/kizu-lang/kizu/discussions).
- [Repository instructions for contributors and agents](AGENTS.md)
- [MIT License](LICENSE)
