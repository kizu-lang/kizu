# Kizu Language Tour

Read the linked source for each chapter and run it from the repository root.
Each program declares its expected output at the end of the source.
`just selfhost` discovers and runs these cases, and CI compares native and WASI
output for the examples that use WASI-supported APIs.

## 1. Basics, types, strings, and constants

`let` binds a value and `var` introduces a mutable binding. Scalar types
include signed integers `i8`, `i16`, `i32`, `i64`, unsigned integers `u8`,
`u16`, `u32`, `u64`, pointer-sized integers `isize` and `usize`, floats
`f32` and `f64`, and `bool`. Integer limits are available as `T::MIN` and
`T::MAX`. The prefixes `0x`, `0b`, and `0o` select hexadecimal, binary,
and octal. Quoted strings interpret escapes. Raw lines introduced by two
backslashes preserve their text.

The example uses a typed `pub const`, groups fields in a `struct`, and uses
`match` to select an `enum` case and unpack a tagged `union` payload.

Run `kizu run examples/tour/basics.kizu`. [Source](../examples/tour/basics.kizu)

## 2. Constrained custom types

`Port` admits the `u16` range from 1 through 65535. `Alignment` combines
the range from 1 through 4096 with the named pure predicate `is_power_of_two`.
The compiler checks literals against the constraint. For runtime input,
`try_from` returns an optional constrained value and `.get()` retrieves its
underlying integer. Zero is outside the `Port` domain, so `?Port` uses it to
encode absence and still occupies two bytes. The example asserts that size.

Run `kizu run examples/tour/constraints.kizu`. [Source](../examples/tour/constraints.kizu)

## 3. Ownership, borrowing, regions, and resources

A parameter written `x: T` borrows read-only. A `var` parameter borrows
mutably and the caller marks the argument with `var`. Use `move` to
hand off ownership. A view from `as_bytes()` lexically freezes its source
against mutation while the borrow is active. Use a local binding or a `with`
projection to give the borrow a scope.

`region r(mem::page_backing())` supplies memory reclaimed at block exit.
Short-lived, request-scoped standard library APIs generally take a
`Region`, with `*_alloc` variants where they offer an explicit `Allocator`.
Use a `BoundedRegion` and its `try_*` APIs when a memory budget can be
exhausted. [Bounded region example](../examples/region_bounded_try.kizu)
When many objects of mixed sizes are freed one at a time over a long run,
`mem::slab` reuses emptied memory across sizes and hands it back to its
backing. [Slab example](../examples/std_mem_slab.kizu)

HTTP's `http::get_in`, `http::headers_new_in`, and `http::parse_url_in`
take `(io, var r, ...)` and store their results in the caller's region.
Use those results within the region's lifetime. Long-lived protocol objects
such as HTTP/2 and HTTP/3 connections, `quic::Endpoint`, and `tls::Connection`
take an explicit `Allocator`, with `(io, allocator, ...)` for constructors
that perform I/O. Existing allocator-based HTTP client helpers such as
`http::get` also use `(io, allocator, ...)`. Release allocator-backed
objects and results with their `deinit` method and the same allocator.

Linear `resource` types require explicit consumption. The example schedules
a consuming method with `defer`. The same pattern closes an `fs::File` or
`net::TcpStream`. Use `errdefer` for cleanup when returning an error during
construction. [File tests](../tests/behavior/src/std_ergonomics/std_ergonomics_test.kizu) ·
[TCP round trip](../examples/net_round_trip.kizu)

Run `kizu run examples/tour/ownership.kizu`. [Source](../examples/tour/ownership.kizu)

## 4. Errors and optionals

`?T` represents presence or absence. Use `if expr |value|` to capture
the present value, or `orelse` to supply a fallback. An optional can be a
union payload or an array element. In an `Array<?i64>`, lookup can distinguish
a missing index from an index that stores `null`.

Declare named cases with `error Name { ... }`. A result of type `E!T`
holds either a successful `T` or an error from `E`. `try` returns the
error to the caller, and `catch` handles it locally. The example uses
`errdefer` to clean up an array if construction fails.

Run `kizu run examples/tour/errors.kizu`. [Source](../examples/tour/errors.kizu)

## 5. Generics, comptime, and reflection

The compiler monomorphizes a generic function for its concrete type
arguments. `comptime` evaluates an expression during compilation, and
`comptime if` selects a branch during compilation. The example instantiates
one function for two types and uses `std::meta::is_struct<T>()` to select
the result. The reflection APIs also expose field names and types.
[Field reflection example](../examples/meta_construct.kizu)

Run `kizu run examples/tour/comptime.kizu`. [Source](../examples/tour/comptime.kizu)

## 6. Concurrency

On native targets, `std::thread::scope` lets workers borrow a shared context.
The example shares read-only data allocated in a `Region` and updates an
`AtomicI64` using explicit memory ordering. The scope joins all workers
before the region expires.

`std::sync` also has `Mutex` and `RwLock` with linear guards that must be
unlocked. A `Condvar` waits with a mutable mutex guard, releasing its lock
while waiting and reacquiring it before returning. A bounded `Channel<T>`
hands values between sender and receiver with a fixed queue capacity.
[Locks](../examples/std_sync_locks.kizu) ·
[Condition variable test](../tests/behavior/src/sync/locks_test.kizu) ·
[Channel](../examples/std_sync_channel.kizu)

Run `kizu run examples/tour/concurrency.kizu`. [Source](../examples/tour/concurrency.kizu)

## 7. Modules, visibility, packages, and the CLI

Declarations are private by default. `pub` exposes functions, types, fields,
methods, and constants to importing modules. An `internal/` module can be
imported from within the subtree rooted at the parent of `internal/`.
The example imports a module under the package root's `internal/` directory.

`kizu.toml` names the package and lists its source roots and dependencies.
Declare a remote package by URL. `kizu fetch` downloads it and records its
SHA-256 pin, or verifies an existing pin. When two dependencies request
different versions of a third package, a root manifest entry selects the
dependency for the whole graph.

Run `kizu run examples/tour/modules`. [Manifest](../examples/tour/modules/kizu.toml) ·
[Entry point](../examples/tour/modules/src/main.kizu) ·
[Internal module](../examples/tour/modules/src/internal/config/config.kizu)

Use `kizu run` to build and execute and `kizu build` to emit an artifact.
`kizu check --target <target>` validates syntax, types, ownership, and
borrowing for the selected target, including scalar widths such as 32-bit
`usize` and `isize` on Wasm. `kizu build` checks target capability availability
after pruning unreachable code. On `wasm32-wasi` and `wasm32-browser`, this is
when reachable uses of unsupported APIs such as `std::fs::File`,
`std::fs::ReadDir`, `std::fs::FileMetadata`, or `std::thread` are rejected.

`kizu test --opt --filter` runs selected test blocks with optimization.
`kizu fmt`, `kizu lint`, and `kizu lsp` handle formatting, source lint,
and editor integration. [CLI reference](../README.md#cli)
