import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


KIZU_SOURCE = """\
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


def verify(compiler):
    with tempfile.TemporaryDirectory(prefix="kizu-direct-abi-") as directory:
        work = Path(directory)
        kizu_source = work / "abi.kizu"
        kizu_source.write_text(KIZU_SOURCE, encoding="utf-8")
        c_source = work / "driver.c"
        c_source.write_text(C_SOURCE, encoding="utf-8")
        division_signal = None
        for flags in ([], ["--opt"], ["-g"]):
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
