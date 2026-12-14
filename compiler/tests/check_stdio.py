import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor


def exchange_tail(child, long_line):
    child.stdin.write(long_line + b"\r\n\nlast\r")
    child.stdin.close()
    return child.stdout.read()


def verify_stdio(command, env):
    long_line = b"a" * 4095 + b"b" * 8192
    with ThreadPoolExecutor(max_workers=1) as pool:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
        ) as child:
            try:
                child.stdin.write(b"ping\r\n")
                child.stdin.flush()
                reply = pool.submit(child.stdout.readline)
                if reply.result(timeout=10) != b"ping\n":
                    raise RuntimeError("stdin did not return the first CRLF line")
                tail = pool.submit(exchange_tail, child, long_line).result(timeout=10)
                expected = (
                    long_line + b"\n\nlast\r\n"
                    b"-9223372036854775808 9223372036854775807 18446744073709551615\n"
                    + b"x" * 9000 + b"\nEOF\n"
                )
                if tail != expected:
                    raise RuntimeError("stdin line boundaries or buffered stdout bytes differ")
                if child.wait(timeout=10) != 0:
                    raise RuntimeError("stdin streaming program failed")
            finally:
                if child.poll() is None:
                    child.kill()

    for params in (["whole"], ["whole", "allocator"]):
        whole = subprocess.run(
            [*command, *params], input=b"0123456789abcdef", capture_output=True, env=env, timeout=10,
        )
        if whole.returncode != 0 or whole.stdout != b"0123456789abcdef\n":
            raise RuntimeError(f"Whole stdin read failed for {params}: {whole.stderr!r}")

        capped = subprocess.run(
            [*command, *params], input=b"0123456789abcdefX", capture_output=True, env=env, timeout=10,
        )
        if capped.returncode == 0 or b"LimitExceeded" not in capped.stderr:
            raise RuntimeError(f"Whole stdin read accepted input past the limit for {params}")

    into = subprocess.run(
        [*command, "whole", "allocator", "into"],
        input=long_line, capture_output=True, env=env, timeout=10,
    )
    if into.returncode != 0 or into.stdout != long_line + b"\n":
        raise RuntimeError(f"Reading stdin into a caller buffer failed: {into.stderr!r}")


if __name__ == "__main__":
    verify_stdio(sys.argv[1:], os.environ)
