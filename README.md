# Kizu

<p align="center">
  <img src="docs/assets/kizu-logo.svg" alt="Kizu logo" width="180">
</p>

Kizu is an explicit, memory-safe systems programming language.

The name comes from the Japanese word *kizu*, meaning “wound” or “scratch”.

> Do not create wounds. Do not hide wounds.

[Language Tour](docs/tour.md) · [Design principles](docs/principles.md) · [日本語版 README](README.ja.md)

- **Self-hosted compiler.** The compiler in [`compiler/`](compiler/) emits x86-64 and ARM64 machine code directly, without an LLVM backend or C compiler. It also targets WebAssembly and emits GPU kernels for Metal and SPIR-V. Native builds call the platform linker directly. A single binary includes the compiler, `fmt`, `lint`, `lsp`, and `test`. In v0.35.0, the Darwin arm64 binary is about 11 MB uncompressed, and release archives range from 4.4 to 4.9 MB across the four platforms. See [GitHub Releases](https://github.com/kizu-lang/kizu/releases) for archive sizes.
- **Explicit safety.** MVS parameters spell out read-only borrowing (`x: T`), mutable borrowing (`var x: T`), and ownership transfer (`move x: T`). Kizu also has lexical freeze, `with` projections, scoped `region` memory, linear `resource` types, typed error unions (`E!T`), and optionals (`?T`). `koto` checks soundness in the [core formal model](spec/core/kizu_core_v1.koto).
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

## Target support matrix

| Tier | Targets | Verification and output |
| --- | --- | --- |
| Tier 1 · Primary | `darwin-arm64`, `linux-amd64`, `linux-arm64`, `wasm32-wasi` | Native release builds bootstrap and smoke-test on their platforms. PR CI runs the full self-host check on Linux amd64 and compares native and WASI example output under Wasmtime. |
| Tier 2 · Supported | `windows-amd64`, `wasm32-browser` | CI cross-builds and tests the Windows compiler. Browser builds can emit a Wasm module and JavaScript loader with `--target wasm32-browser --emit esm`. |
| Tier 3 · Cross-built | `windows-arm64` | `--triple aarch64-w64-windows-gnu` builds an ARM64 PE32+ executable. CI cross-builds and links ARM64 Windows programs and inspects the image; it does not run them on ARM64 Windows. |
| Experimental · Opt-in and subject to change | `metal` (Metal output), `spirv` (Vulkan) | Use `--target metal` for Metal Shading Language and `--target spirv` for a Vulkan SPIR-V module. |

Native builds use the platform linker. `--target native --emit unit-obj` emits an object
without invoking a linker.

## Standard library overview and stability

These tiers describe the maturity of the [standard library](lib/kizu/std/)
during 0.x. APIs can change and availability depends on target capabilities.

| Stability | Modules |
| --- | --- |
| Core · Stable tier | `mem`, `array`, `map`, `string`, `arena`, `fmt`, `float`, `io`, `fs`, `path`, `process`, `net`, `time`, `date`, `math`, `rand`, `sort`, `unicode`, `encoding`, `json`, `compress`, `crypto`, `tls`, `http` (HTTP/1.1, HTTP/2, HTTP/3, WebSocket), `sync`, `thread`, `testing`, `meta`, `target` |
| Experimental | `quic`, `gpu`, `coro`, `simd`, `machine` |

## Getting a binary and developing

Download a prebuilt archive from [GitHub Releases](https://github.com/kizu-lang/kizu/releases). On Windows, add [llvm-mingw](https://github.com/mstorsjo/llvm-mingw)'s `bin` directory to `PATH` for linking.

```sh
nix develop
pre-commit install
just run examples/hello.kizu  # Build stage1 and run the example
just check                   # Run the commit checks
just selfhost                # Run the full bootstrap checks
just spec-core               # Check the core model with koto
just --list                  # List available recipes
```

## CLI

| Command | Purpose |
| --- | --- |
| `kizu run` | Build and run a native executable. |
| `kizu test` | Build and run top-level test blocks. |
| `kizu check` | Check types, ownership, and borrows. Use `--target` to select the target. |
| `kizu parse` | Parse a source file. |
| `kizu build` | Emit native, WebAssembly, or GPU artifacts. |
| `kizu ir` | Print the compiler's intermediate representation. |
| `kizu fmt` | Format or check source formatting. |
| `kizu lint` | Check for unused private code and enforce source comment rules. Use `--comments-only` to check only comments. |
| `kizu lsp` | Start the language server. |
| `kizu init` | Scaffold a package. |
| `kizu fetch` | Fetch and pin remote package dependencies. |
| `kizu cache status` / `kizu cache prune` | Inspect or clear the local build cache. |
| `kizu version` | Print the compiler version. |

```sh
kizu test --opt --filter "std testing assertions" examples/std_testing.kizu
kizu check --target wasm32-wasi examples/hello.kizu
kizu build --target native -g --opt -o hello examples/hello.kizu
```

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

- [Runnable examples](examples/README.md)
- [Formal models and verification](spec/README.md)
- [Contributing](CONTRIBUTING.md). Maintainers open PRs and issues. Everyone can post in [GitHub Discussions](https://github.com/kizu-lang/kizu/discussions).
- [Repository instructions for contributors and agents](AGENTS.md)
- [MIT License](LICENSE)
