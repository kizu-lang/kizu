import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


CIMPORT_HEADER = r"""
#include <stddef.h>
#include <stdint.h>

#define CAPACITY (1U << 4)
#define SCALE 0.5f
#define TITLE "ab" "\x63"
#define UNIT 1 + 2
#define FACTOR UNIT * 3
#define MIXED (-1L + 0u)
#define MASK (~0UL)
#define STEP 1L
#define SHIFT (1ULL << 40)

typedef struct Database Database;
typedef struct Statement Statement;
typedef int (*Visitor)(void *, int);
typedef intptr_t ssize_t;
typedef unsigned long DWORD;
typedef int BOOL;
typedef uintptr_t ULONG_PTR;

struct Options { unsigned char key[CAPACITY]; Visitor visitor; };
struct Packet {
    unsigned char tag;
    long sequence;
    _Bool ready;
    wchar_t symbol;
    float position[3];
    int matrix[2][4];
    struct Options options;
};
struct Vector { float v[3]; };
struct Adapters { struct Vector (*transform)(struct Vector); };
struct Matrix { double v[2][2]; };
struct Mixed { float f[2]; int n[2]; };
struct Small { unsigned char key[8]; };
struct Nine { unsigned char key[9]; };
struct Cell { float value; unsigned char tag; };
struct Cells { struct Cell items[2]; };
struct Unsupported { unsigned int flag : 1; };

const char *database_name(void);
int open_database(const char *, Database **);
int visit(Database *, Visitor, void *);
int close_database(Database *);
Visitor visitor_for(_Bool);
int run_hook(struct Options, int (*)(void *, int), void *);
struct Vector vector_roundtrip(struct Vector);
struct Adapters make_adapters(void);
struct Matrix matrix_roundtrip(struct Matrix);
struct Mixed mixed_roundtrip(struct Mixed);
struct Small small_roundtrip(struct Small);
struct Nine nine_roundtrip(struct Nine);
struct Cells cells_roundtrip(struct Cells);
struct Packet packet_roundtrip(struct Packet);
ssize_t count_data(size_t, ptrdiff_t, intptr_t);
BOOL query(DWORD, ULONG_PTR);
char char_value(void);
wchar_t wchar_value(void);
int add_values(int, ...);
"""


CIMPORT_KIZU = r"""
extern "c" struct AlignedOptions {
    prefix: u8,
    item: Options,
}

extern "c" struct AlignedPacket {
    prefix: u8,
    item: Packet,
}

extern "c" struct AlignedCell {
    prefix: u8,
    item: Cell,
}

export "c" fn imported_layout(which: i32) -> usize {
    if which == 0 { return mem::size_of<Options>(); }
    if which == 1 { return mem::size_of<AlignedOptions>() - mem::size_of<Options>(); }
    if which == 2 { return mem::size_of<Packet>(); }
    if which == 3 { return mem::size_of<AlignedPacket>() - mem::size_of<Packet>(); }
    if which == 4 { return mem::size_of<Cell>(); }
    return mem::size_of<AlignedCell>() - mem::size_of<Cell>();
}

export "c" fn accumulate(context: ?ptr<void>, value: i32) -> i32 {
    let raw = context orelse return value + 5;
    let total = unsafe cast<ptr<i32>>(raw);
    let result = unsafe ptr_read(total) + value;
    unsafe ptr_write(total, result);
    return result;
}

export "c" fn run_database(out: ptr<?ptr<Database>>, context: ptr<void>) -> i32 {
    let name = unsafe database_name() orelse return -1;
    if unsafe open_database(name, out) != 0 { return -2; }
    let db = unsafe ptr_read(out) orelse return -3;
    if unsafe visit(db, accumulate, context) != 12 { return -4; }
    if unsafe visit(db, null, context) != 77 { return -5; }
    let cb = unsafe visitor_for(true) orelse return -6;
    if unsafe cb(null, 7) != 28 { return -7; }
    if unsafe visitor_for(false) |_| { return -8; }
    let options = Options { key: [16]u8{}, visitor: accumulate };
    if unsafe run_hook(options, cb, context) != 22 { return -9; }
    return unsafe close_database(db);
}

export "c" fn fill_packet(out: ptr<Packet>) -> void {
    var key = [16]u8{};
    key[0] = 11;
    key[15] = 127;
    let options = Options { key: key, visitor: accumulate };
    let packet = Packet {
        tag: 71, sequence: -12345, ready: true, symbol: 321,
        position: [3]f32{ 0.5, 1.5, 2.5 },
        matrix: [2][4]i32{ [4]i32{ 1, 2, 3, 4 }, [4]i32{ 5, 6, 7, 8 } },
        options: options,
    };
    unsafe ptr_write(out, packet);
}

export "c" fn check_packet(input: ptr<Packet>) -> i32 {
    let value = unsafe ptr_read(input);
    let result = unsafe packet_roundtrip(value);
    let visit_fn = result.options.visitor orelse return -1;
    if unsafe visit_fn(null, 3) != 12 { return -2; }
    if result.sequence != -12346 - STEP or result.ready or result.symbol != 322 { return -3; }
    if result.position[1] != 3.5 or result.matrix[1][3] != 42 { return -4; }
    if result.options.key[15] != 128 { return -5; }
    return cast<i32>(result.tag);
}

export "c" fn check_arrays() -> i32 {
    let v = unsafe vector_roundtrip(Vector { v: [3]f32{ 1.0, 2.0, 3.0 } });
    if v.v[0] != 3.0 or v.v[1] != 5.0 or v.v[2] != 7.0 { return 1; }
    let adapters = unsafe make_adapters();
    let transform = adapters.transform orelse return 7;
    let v2 = unsafe transform(v);
    if v2.v[0] != 7.0 or v2.v[2] != 15.0 { return 8; }
    let m = unsafe matrix_roundtrip(Matrix { v: [2][2]f64{ [2]f64{ 1.0, 2.0 }, [2]f64{ 3.0, 4.0 } } });
    if m.v[0][1] != 5.0 or m.v[1][0] != 7.0 { return 2; }
    let mix = unsafe mixed_roundtrip(Mixed { f: [2]f32{ 7.5, 8.5 }, n: [2]i32{ 5, 9 } });
    if mix.f[1] != 13.5 or mix.n[1] != 14 { return 3; }
    let small = unsafe small_roundtrip(Small { key: [8]u8{ 1, 2, 3, 4, 5, 6, 7, 8 } });
    if small.key[7] != 9 { return 4; }
    let nine = unsafe nine_roundtrip(Nine { key: [9]u8{ 1, 2, 3, 4, 5, 6, 7, 8, 9 } });
    if nine.key[8] != 11 { return 5; }
    let cells = unsafe cells_roundtrip(Cells { items: [2]Cell{ Cell { value: 2.0, tag: 1 }, Cell { value: 4.0, tag: 3 } } });
    if cells.items[1].value != 6.0 or cells.items[0].tag != 4 { return 6; }
    return 0;
}

export "c" fn check_widths(n: usize, diff: isize, base: isize, address: usize) -> isize {
    if unsafe query(MASK, address) != 1 { return 0; }
    return unsafe count_data(n, diff, base);
}

export "c" fn check_scalars() -> i64 {
    if unsafe count_data(303, -100, -2) != 201 { return 1; }
    if SHIFT != 1099511627776 { return 2; }
    if unsafe add_values(2, cast<i32>(25), cast<i32>(17)) != 42 { return 3; }
    if FACTOR != 7 or SCALE != 0.5 or mem::len(TITLE) != 3 or TITLE[2] != 99 { return 4; }
    return cast<i64>(MIXED);
}

export "c" fn char_as_integer() -> i64 {
    return cast<i64>(unsafe char_value());
}

export "c" fn wchar_as_integer() -> i64 {
    return cast<i64>(unsafe wchar_value());
}
"""


CIMPORT_C = r"""
#include "api.h"
#include <stdarg.h>
#include <string.h>

extern size_t imported_layout(int);
extern int run_database(Database **, void *);
extern void fill_packet(struct Packet *);
extern int check_packet(struct Packet *);
extern int check_arrays(void);
extern intptr_t check_widths(size_t, ptrdiff_t, intptr_t, uintptr_t);
extern int64_t check_scalars(void);
extern int64_t char_as_integer(void);
extern int64_t wchar_as_integer(void);

struct Database { int value; };
static Database database = { 10 };

const char *database_name(void) { return TITLE; }

int open_database(const char *name, Database **out) {
    if (strcmp(name, "abc") != 0) return -1;
    *out = &database;
    return 0;
}

int visit(Database *db, Visitor cb, void *ctx) {
    assert(db == &database);
    return cb ? cb(ctx, db->value) : 77;
}

int close_database(Database *db) { return db == &database ? 0 : -1; }

static int multiply(void *ctx, int x) { (void)ctx; return x * 4; }
Visitor visitor_for(_Bool enabled) { return enabled ? multiply : NULL; }

int run_hook(struct Options options, Visitor cb, void *ctx) {
    assert(options.visitor(NULL, 4) == 9);
    return options.visitor(ctx, 2) + cb(NULL, 2);
}

struct Vector vector_roundtrip(struct Vector v) {
    for (int i = 0; i < 3; ++i) v.v[i] = 2 * v.v[i] + 1;
    return v;
}

struct Adapters make_adapters(void) {
    struct Adapters adapters = { vector_roundtrip };
    return adapters;
}

struct Matrix matrix_roundtrip(struct Matrix m) {
    m.v[0][1] += m.v[1][0];
    m.v[1][0] += m.v[1][1];
    return m;
}

struct Mixed mixed_roundtrip(struct Mixed x) {
    x.f[1] += x.n[0];
    x.n[1] += x.n[0];
    return x;
}

struct Small small_roundtrip(struct Small x) { x.key[7] += x.key[0]; return x; }
struct Nine nine_roundtrip(struct Nine x) { x.key[8] += x.key[1]; return x; }

struct Cells cells_roundtrip(struct Cells x) {
    x.items[1].value += x.items[0].value;
    x.items[0].tag += x.items[1].tag;
    return x;
}

struct Packet packet_roundtrip(struct Packet p) {
    assert(p.tag == 71 && p.ready && p.symbol == 321);
    assert(p.matrix[0][2] == 3 && p.matrix[1][3] == 40);
    p.sequence -= 2;
    p.ready = 0;
    p.symbol++;
    p.position[1] += 2;
    p.matrix[1][3] += 2;
    p.options.key[15]++;
    p.options.visitor = multiply;
    return p;
}

ssize_t count_data(size_t n, ptrdiff_t d, intptr_t i) { return (ssize_t)n + d + i; }
BOOL query(DWORD code, ULONG_PTR p) { return code == MASK && p == UINTPTR_MAX - 1; }
char char_value(void) { return (char)-1; }
wchar_t wchar_value(void) { return (wchar_t)-1; }

int add_values(int count, ...) {
    va_list args;
    va_start(args, count);
    int total = 0;
    for (int i = 0; i < count; ++i) total += va_arg(args, int);
    va_end(args);
    return total;
}

static void verify_imports(void) {
    assert(imported_layout(0) == sizeof(struct Options));
    assert(imported_layout(1) == _Alignof(struct Options));
    assert(imported_layout(2) == sizeof(struct Packet));
    assert(imported_layout(3) == _Alignof(struct Packet));
    assert(imported_layout(4) == sizeof(struct Cell));
    assert(imported_layout(5) == _Alignof(struct Cell));
    struct Packet p = {0};
    fill_packet(&p);
    unsigned char *bytes = (unsigned char *)&p;
    assert(bytes[offsetof(struct Packet, tag)] == 71);
    assert(bytes[offsetof(struct Packet, ready)] == 1);
    long sequence;
    wchar_t symbol;
    memcpy(&sequence, bytes + offsetof(struct Packet, sequence), sizeof sequence);
    memcpy(&symbol, bytes + offsetof(struct Packet, symbol), sizeof symbol);
    assert(sequence == -12345 && symbol == 321);
    for (int i = 0; i < 3; ++i) {
        float pos;
        memcpy(&pos, bytes + offsetof(struct Packet, position) + i * sizeof pos, sizeof pos);
        assert(pos == i + SCALE);
    }
    for (int i = 0; i < 8; ++i) {
        int n;
        memcpy(&n, bytes + offsetof(struct Packet, matrix) + i * sizeof n, sizeof n);
        assert(n == i + 1);
    }
    unsigned char *options = bytes + offsetof(struct Packet, options);
    assert(options[offsetof(struct Options, key)] == 11);
    assert(options[offsetof(struct Options, key) + 15] == 127);
    Visitor visitor;
    memcpy(&visitor, options + offsetof(struct Options, visitor), sizeof visitor);
    assert(visitor(NULL, 3) == 8);
    int updated = 40;
    memcpy(bytes + offsetof(struct Packet, matrix) + 7 * sizeof updated, &updated, sizeof updated);
    assert(check_packet(&p) == 71);
    assert(check_arrays() == 0);
    Database *out = NULL;
    int context = 2;
    assert(run_database(&out, &context) == 0);
    assert(out == &database && context == 14);
    assert(char_as_integer() == (int64_t)(char)-1);
    assert(wchar_as_integer() == (int64_t)(wchar_t)-1);
    size_t high = SIZE_MAX / 8;
    ptrdiff_t diff = -(ptrdiff_t)(high / 4);
    intptr_t base = -(intptr_t)(high / 2);
    assert(check_widths(high, diff, base, UINTPTR_MAX - 1) == (intptr_t)high + diff + base);
    assert(check_scalars() == (int64_t)MIXED);
}
"""


KIZU_SOURCE = """\
extern "c" struct Block32 {
    x: i64,
    y: f64,
    z: i64,
    w: i64,
}

extern "c" fn external_block(p: Block32) -> Block32

fn internal_block(p: Block32, n: i64) -> Block32 {
    if n == 0 {
        return p;
    }
    let q = internal_block(p, n - 1);
    return Block32 { x: q.w, y: q.y, z: q.x, w: q.z };
}

export "c" fn block_roundtrip(input: ptr<Block32>, out: ptr<Block32>) -> void {
    let p = unsafe ptr_read(input);
    let q = internal_block(p, 1);
    let result = unsafe external_block(q);
    unsafe ptr_write(out, result);
}

extern "c" fn weight(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64) -> i64

fn direct(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64, i: i64) -> i64 {
    if a == 0 {
        return b + 3 * c + 5 * d + 7 * e + 11 * f + 13 * g + 17 * h + 19 * i;
    }
    return a + direct(a - 1, c, d, e, f, g, h, i, b);
}

fn address_taken(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64) -> i64 {
    return a + 2 * b + 3 * c + 4 * d + 5 * e + 6 * f + 7 * g + 8 * h;
}

fn apply(callback: fn(i64, i64, i64, i64, i64, i64, i64, i64) -> i64,
    a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64) -> i64 {
    return callback(a, b, c, d, e, f, g, h);
}

fn count_present(var flags: [77]bool) -> i64 {
    var count = 0;
    for 0..77 |i| {
        if flags[i] {
            count = count + 1;
        }
    }
    return count;
}

fn ascii_digit(byte: u8) -> bool {
    return byte >= 48 and byte <= 57;
}

export "c" fn count_flags(first: i64, second: i64, byte: u8) -> i64 {
    var flags = [77]bool{};
    for 0..77 |i| {
        flags[i] = true;
    }
    flags[first] = false;
    flags[second] = false;
    if !ascii_digit(byte) {
        return 0 - count_present(var flags);
    }
    return count_present(var flags);
}

export "c" fn count_strided(start: i64, stride: i64) -> i64 {
    var flags = [77]bool{};
    for 0..77 |i| {
        flags[i] = true;
    }
    var i = start;
    while i < 77 {
        flags[i] = false;
        i = i + stride;
    }
    return count_present(var flags);
}

export "c" fn exercise(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64) -> i64 {
    return direct(a, b, c, d, e, f, g, h, a + h) + apply(address_taken, a, b, c, d, e, f, g, h)
        + unsafe weight(a, b, c, d, e, f, g, h);
}

export "c" fn recursive_paths(depth: i64, leaf: i64) -> i64 {
    if depth < 2 {
        return leaf + depth;
    }
    return recursive_paths(depth - 1, leaf) + recursive_paths(depth - 2, leaf);
}

fn guarded_walk(limit: i64, step: i64, seed: i64, a: i64, b: i64, c: i64, d: i64) -> i64 {
    var start = seed;
    if start < 0 {
        start = 0 - start;
        if step == 0 {
            return start + b;
        }
    }
    if limit <= start {
        return start + a;
    }
    if step <= 0 {
        return start + b;
    }
    var total = seed;
    var i = start;
    while i < limit {
        if i == c {
            total = total + unsafe weight(i, step, seed, a, b, c, d, limit);
        }
        total = total + i + d;
        i = i + step;
    }
    return total;
}

export "c" fn divide_after_load(count: i64, offset: i64, divisor: i64) -> i64 {
    let values = [2]i64{ 15, 37 };
    var result = 0;
    for 0..count |i| {
        let n = values[i + offset];
        result = result + n / divisor + n % divisor;
    }
    return result;
}

export "c" fn guarded_entry(limit: i64, step: i64, seed: i64, trigger: i64) -> i64 {
    return guarded_walk(limit, step, seed, 11, 13, trigger, 23);
}

"""


C_SOURCE = """\
#include <assert.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
""" + CIMPORT_C + """

struct Block32 { int64_t x; double y; int64_t z; int64_t w; };
extern void block_roundtrip(struct Block32 *, struct Block32 *);

struct Block32 external_block(struct Block32 p) {
    p.w += 10;
    return p;
}

extern int64_t divide_after_load(int64_t, int64_t, int64_t);

extern int64_t count_strided(int64_t, int64_t);
extern int64_t count_flags(int64_t, int64_t, uint8_t);
extern int64_t exercise(int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t);
extern int64_t recursive_paths(int64_t, int64_t);
extern int64_t guarded_entry(int64_t, int64_t, int64_t, int64_t);

int64_t weight(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f, int64_t g, int64_t h) {
    return 17*a + 13*b + 11*c + 7*d + 5*e + 3*f + 2*g + h;
}

static void record_signal(int code) {
    _Exit(code);
}

int main(int argc, char **argv) {
    if (argc > 1) {
        signal(SIGFPE, record_signal);
        signal(SIGILL, record_signal);
        signal(SIGABRT, record_signal);
#ifdef SIGTRAP
        signal(SIGTRAP, record_signal);
#endif
        divide_after_load(1, argc == 2 ? 0 : 2, 0);
        return 0;
    }
    verify_imports();
    struct Block32 value = {1, -2.5, 3, 4};
    struct Block32 result;
    block_roundtrip(&value, &result);
    assert(result.x == 4 && result.y == -2.5 && result.z == 1 && result.w == 13);
    assert(divide_after_load(0, 2, 0) == 0);
    assert(divide_after_load(2, 0, 7) == 10);
    const int64_t rotated = 1 + 3 + 3*4 + 5*5 + 7*6 + 11*7 + 13*8 + 17*9 + 19*2;
    const int64_t indirect = 1 + 2*2 + 3*3 + 4*4 + 5*5 + 6*6 + 7*7 + 8*8;
    assert(exercise(1, 2, 3, 4, 5, 6, 7, 8) ==
           rotated + indirect + weight(1, 2, 3, 4, 5, 6, 7, 8));
    assert(count_flags(0, 76, 47) == -75);
    assert(count_flags(31, 32, 48) == 75);
    assert(count_flags(64, 64, 57) == 76);
    assert(count_flags(16, 76, 58) == -75);
    assert(count_strided(0, 1) == 0);
    assert(count_strided(1, 2) == 39);
    assert(count_strided(0, 4) == 57);
    assert(count_strided(70, 15) == 76);
    assert(count_strided(77, 1) == 77);
    assert(recursive_paths(0, 7) == 7);
    assert(recursive_paths(1, 7) == 8);
    assert(recursive_paths(2, 7) == 15);
    assert(recursive_paths(7, 7) == 160);
    assert(guarded_entry(2, 1, -3, 1) == 14);
    assert(guarded_entry(6, 0, 2, 1) == 15);
    assert(guarded_entry(6, 0, -2, 1) == 15);
    assert(guarded_entry(6, 2, 1, 2) == 79);
    assert(guarded_entry(6, 2, -1, 3) == 77 + weight(3, 2, -1, 11, 13, 3, 23, 6));
    return 0;
}
"""


NATIVE_TARGETS = (
    "aarch64-apple-darwin", "x86_64-apple-darwin",
    "aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu",
    "aarch64-w64-windows-gnu", "x86_64-w64-windows-gnu",
)


def import_bindings(compiler, header, target="native"):
    args = [compiler, "cimport", "--target", target, "--report", "json", header]
    result = subprocess.run(args, capture_output=True, timeout=30)
    assert result.returncode == 3, (target, result)
    again = subprocess.run(args, capture_output=True, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (again.returncode, again.stdout, again.stderr)
    report = json.loads(result.stderr)
    warnings = [(d["name"], d["code"]) for d in report["diagnostics"] if d["severity"] == "warning"]
    assert warnings == [("Unsupported", "E_BITFIELD")], (target, report)
    assert report["counts"]["opaque"] == 2 and report["counts"]["skipped"] == 1, report
    if target != "native":
        assert report["target"] == target
    resolved = report["target"]
    abi = "ILP32" if resolved.startswith("wasm32-") else "LLP64" if "windows" in resolved else "LP64"
    assert report["abi"] == abi, report
    source = header.with_suffix(".kizu")
    source.write_bytes(result.stdout)
    check_target = target if target.startswith("wasm32-") else "native"
    for flags in (("check", "--target", check_target), ("lint",), ("lint", "--comments-only"), ("fmt", "--check")):
        subprocess.run([compiler, *flags, source], capture_output=True, check=True, timeout=30)
    return result.stdout.decode()


def cross_imports(compiler, header):
    source = header.with_name("reachable.kizu")
    for target in NATIVE_TARGETS:
        bindings = import_bindings(compiler, header, target)
        source.write_text('import std::mem;\n' + bindings + CIMPORT_KIZU, encoding="utf-8")
        obj = header.with_name(target + ".o")
        env = dict(os.environ)
        if "darwin" in target and not env.get("MACOSX_DEPLOYMENT_TARGET"):
            env["MACOSX_DEPLOYMENT_TARGET"] = "17.0"
        subprocess.run(
            [compiler, "build", "--target", "native", "--triple", target, "--emit", "unit-obj", "-o", obj, source],
            env=env, check=True, timeout=60,
        )
        data = obj.read_bytes()
        arm = target.startswith("aarch64-")
        if "windows" in target:
            assert int.from_bytes(data[:2], "little") == (0xAA64 if arm else 0x8664), target
        elif "linux" in target:
            assert data[:4] == b"\x7fELF" and int.from_bytes(data[18:20], "little") == (183 if arm else 62), target
        else:
            assert int.from_bytes(data[:4], "little") == 0xFEEDFACF, target
            assert int.from_bytes(data[4:8], "little") == (0x0100000C if arm else 0x01000007), target
    for target in ("wasm32-browser", "wasm32-wasi"):
        bindings = import_bindings(compiler, header, target)
        source.write_text(bindings + "fn main() -> void { print(FACTOR); }\n", encoding="utf-8")
        output = header.with_name(target + ".wasm")
        build = [compiler, "build", "--target", target, "--emit", "wasm", "-o", output, source]
        subprocess.run(build, check=True, timeout=60)
        assert output.read_bytes()[:4] == b"\0asm"
        source.write_text(bindings + "fn main() -> void { print(unsafe query(1, 2)); }\n", encoding="utf-8")
        rejected = subprocess.run(build, capture_output=True, timeout=60)
        assert rejected.returncode != 0 and b"extern" in rejected.stderr, (target, rejected)


CACHE_PROGRAM = """
struct Quad {
    a: i64,
    b: i64,
    c: i64,
    d: i64,
}

FUNCTIONS

fn dispatch(f: fn(Quad, i64) -> Quad, p: Quad, n: i64) -> Quad {
    return f(p, n);
}

fn main() -> void {
    let p = Quad { a: 2, b: 3, c: 5, d: 7 };
    let x = alpha(p, 1);
    let y = beta(x, 2);
    let z = INVOKE;
    print(x.d + y.c * 10 + z.b * 100 + z.a * 1000);
}
"""

CACHE_FUNCTION = """
fn NAME(p: Quad, depth: i64) -> Quad {
    if depth == 3 { return Quad { a: p.d + 12, b: p.a, c: p.b, d: p.c }; }
    if depth == 4 { return Quad { a: p.d + 19, b: p.a, c: p.b, d: p.c }; }
    if depth == 5 { return Quad { a: p.d + 28, b: p.a, c: p.b, d: p.c }; }
    if depth == 6 { return Quad { a: p.d + 39, b: p.a, c: p.b, d: p.c }; }
    if depth == 7 { return Quad { a: p.d + 52, b: p.a, c: p.b, d: p.c }; }
    if depth == 0 { return p; }
    let q = NAME(p, depth - 1);
    return Quad { a: q.d, b: q.a, c: q.b, d: q.c };
}
"""


def cache_transitions(compiler, work):
    source = work / "roundtrip.kizu"
    env = dict(os.environ, KIZU_CACHE_DIR=str(work / "cache"))
    binary = work / "roundtrip"
    sequence = [(False, False), (True, False), (True, True), (False, True), (False, False)]
    for address_taken, reverse in sequence:
        order = ["beta", "alpha"] if reverse else ["alpha", "beta"]
        functions = "".join(CACHE_FUNCTION.replace("NAME", name) for name in order)
        invoke = "dispatch(alpha, y, 1)" if address_taken else "alpha(y, 1)"
        source.write_text(CACHE_PROGRAM.replace("FUNCTIONS", functions).replace("INVOKE", invoke))
        command = [compiler, "build", "--target", "native", "--opt", "-o", binary, source]
        for _ in range(2):
            subprocess.run(command, env=env, check=True, capture_output=True, timeout=60)
            result = subprocess.run([binary], capture_output=True, check=True, timeout=10)
            assert result.stdout.strip() == b"2375", (address_taken, reverse, result.stdout)
    env["KIZU_CACHE_DIR"] = str(work / "elf-cache")
    obj = work / "roundtrip.o"
    command = [compiler, "build", "--target", "native", "--triple", "x86_64-unknown-linux-gnu",
               "--opt", "--emit", "unit-obj", "-o", obj, source]
    subprocess.run(command, env=env, check=True, capture_output=True, timeout=60)
    cold = obj.read_bytes()
    source.write_text(source.read_text() + "\n")
    subprocess.run(command, env=env, check=True, capture_output=True, timeout=60)
    assert obj.read_bytes() == cold, "cold and restored aggregate functions differ"


def verify(compiler):
    with tempfile.TemporaryDirectory(prefix="kizu-direct-abi-") as directory:
        work = Path(directory)
        cache_transitions(compiler, work)
        kizu_source = work / "abi.kizu"
        header = work / "api.h"
        header.write_text(CIMPORT_HEADER, encoding="utf-8")
        cross_imports(compiler, header)
        bindings = import_bindings(compiler, header)
        kizu_source.write_text('import std::mem;\n' + bindings + CIMPORT_KIZU + KIZU_SOURCE, encoding="utf-8")
        c_source = work / "driver.c"
        c_source.write_text(C_SOURCE, encoding="utf-8")
        division_signal = None
        for flags in ([], ["--opt"], ["--opt=size"], ["-g"], ["--opt", "-g"], ["--opt=size", "-g"]):
            obj = work / "abi.o"
            binary = work / "driver"
            subprocess.run(
                [compiler, "build", "--target", "native", "--emit", "obj",
                 *flags, "-o", obj, kizu_source],
                check=True,
            )
            subprocess.run(
                [os.environ.get("CC", "cc"), "-O3", c_source, obj, "-o", binary],
                check=True,
            )
            subprocess.run([binary], check=True)
            if os.name == "posix":
                fault = subprocess.run([binary, "zero"], capture_output=True)
                if division_signal is None:
                    division_signal = fault.returncode
                if fault.returncode not in (signal.SIGFPE, signal.SIGTRAP, signal.SIGILL) or fault.returncode != division_signal:
                    raise AssertionError((flags, division_signal, fault.returncode, fault.stderr))
                bounds = subprocess.run([binary, "zero", "bounds"], capture_output=True)
                if bounds.returncode != signal.SIGABRT or b"index is 2, length is 2" not in bounds.stderr:
                    raise AssertionError((flags, bounds.returncode, bounds.stderr))


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
