import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "competitive"

CASES = {
    "01_fast_io": {
        "signed values and CRLF": (b"5\r\n3 -7 0 10 -2\r\n", b"4 -7 10\n"),
        "single value without a newline": (b"1\n-9", b"-9 -9 -9\n"),
    },
    "02_sort_bsearch": {
        "duplicates, prefixes, and missing keys": (
            b"6 6\npear apple kiwi apple app pear\na app apples kiwi pear plum\n",
            b"0\n0\n2\n2\n3\n4\n",
        ),
        "empty coordinate set": (b"0 2\nalpha omega\n", b"0\n0\n"),
    },
    "03_map_prefix_sum": {
        "range sums and global frequencies": (
            b"5 4\n3 -2 3 7 -2\n0 5 3\n1 2 -2\n2 5 7\n4 4 99\n",
            b"9 2\n-2 2\n8 1\n0 0\n",
        ),
        "empty array": (b"0 1\n0 0 0\n", b"0 0\n"),
    },
    "04_dsu": {
        "join components and repeat a union": (
            b"5 9\n1 0 4\n0 0 1\n0 2 3\n1 0 3\n0 1 3\n1 0 2\n0 0 2\n1 3 1\n1 4 2\n",
            b"0\n0\n1\n1\n0\n",
        ),
        "singleton": (b"1 2\n0 0 0\n1 0 0\n", b"1\n"),
    },
    "05_bfs_grid": {
        "detour around walls": (b"3 4\nS#G.\n.#..\n....\n", b"6\n"),
        "unreachable goal": (b"2 3\nS#G\n.#.\n", b"-1\n"),
        "single row": (b"1 2\nSG\n", b"1\n"),
    },
    "06_dijkstra": {
        "parallel edges, zero weight, and obsolete heap entries": (
            b"5 7 0 4\n0 1 2\n0 1 8\n0 2 1\n2 1 0\n1 3 1\n3 4 6\n0 4 20\n",
            b"8\n",
        ),
        "unreachable in a directed graph": (b"3 2 2 0\n0 1 4\n1 2 5\n", b"-1\n"),
        "disconnected components": (b"4 2 0 3\n0 1 1\n2 3 1\n", b"-1\n"),
        "source equals target": (b"1 0 0 0\n", b"0\n"),
    },
    "07_segtree": {
        "non-power-of-two length and assignment": (
            b"5 6\n3 1 4 1 5\n1 0 5\n0 2 -4\n1 1 4\n1 2 3\n1 5 5\n1 3 5\n",
            b"14\n-2\n-4\n0\n6\n",
        ),
        "single element": (b"1 3\n8\n1 0 1\n0 0 2\n1 0 1\n", b"8\n2\n"),
    },
    "08_dp_knapsack": {
        "best combination fits exactly": (b"4 7\n3 5\n4 6\n2 4\n7 10\n", b"11\n"),
        "item cannot be used twice": (b"1 6\n3 10\n", b"10\n"),
        "zero capacity with zero-weight items": (b"3 0\n0 3\n0 4\n1 10\n", b"7\n"),
    },
    "09_mod_comb": {
        "boundaries and modular reduction": (
            b"50 7\n0 0\n5 0\n5 5\n5 2\n5 6\n5 -1\n50 25\n",
            b"1\n1\n1\n10\n0\n0\n927528656\n",
        ),
        "zero precompute limit": (b"0 2\n0 0\n0 1\n", b"1\n0\n"),
    },
}


def verify(kizu, build_dir):
    sources = sorted(EXAMPLES.glob("*.kizu"))
    names = {source.stem for source in sources}
    if names != CASES.keys():
        raise SystemExit(
            f"competitive examples without cases: {sorted(names - CASES.keys())}; "
            f"cases without examples: {sorted(CASES.keys() - names)}"
        )

    suffix = ".exe" if sys.platform == "win32" else ""
    for source in sources:
        executable = build_dir / (source.stem + suffix)
        for args in [
            ("fmt", "--check", source),
            ("lint", source),
            ("build", "--target", "native", "--opt", "-o", executable, source),
        ]:
            subprocess.run([kizu, *args], check=True, timeout=30)

        for name, (stdin, expected) in CASES[source.stem].items():
            result = subprocess.run([executable], input=stdin, capture_output=True, timeout=30)
            if result.returncode != 0 or result.stdout != expected:
                raise SystemExit(
                    f"{source.name} ({name}) exited with {result.returncode}\n"
                    f"expected stdout: {expected!r}\n"
                    f"actual stdout:   {result.stdout!r}\n"
                    f"stderr: {result.stderr!r}"
                )

    print(f"competitive examples: ok ({len(sources)} programs, {sum(map(len, CASES.values()))} cases)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify standalone Kizu programs with piped stdin.")
    parser.add_argument("kizu")
    args = parser.parse_args()
    kizu = Path(shutil.which(args.kizu) or args.kizu).resolve()
    with tempfile.TemporaryDirectory(prefix="kizu-competitive-") as temp:
        verify(kizu, Path(temp))
