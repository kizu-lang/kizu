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

    region = subprocess.run(
        [*command, "whole"], input=b"0123456789abcdef", capture_output=True, env=env, timeout=10,
    )
    if region.returncode != 0 or region.stdout != b"0123456789abcdef\n":
        raise RuntimeError(f"Region stdin read failed: {region.stderr!r}")

    capped = subprocess.run(
        [*command, "whole"], input=b"0123456789abcdefX", capture_output=True, env=env, timeout=10,
    )
    if capped.returncode == 0 or b"LimitExceeded" not in capped.stderr:
        raise RuntimeError(f"Region stdin read accepted input past the limit: {capped.stderr!r}")


if __name__ == "__main__":
    verify_stdio(sys.argv[1:], os.environ)
