"""Run TLS 1.3 X25519MLKEM768 loopback tests with OpenSSL 3.5+."""

import argparse
import os
from pathlib import Path
import re
import selectors
import shutil
import socket
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
CERT = ROOT / "examples/fixtures/tls/localhost-p256.pem"
KEY = CERT.with_suffix(".key.pem")
GROUP = "X25519MLKEM768"
TIMEOUT = 15


def read_port(peer):
    with selectors.DefaultSelector() as watch:
        watch.register(peer.stdout, selectors.EVENT_READ)
        if not watch.select(TIMEOUT):
            raise TimeoutError("Kizu server did not announce its port")
        return int(peer.stdout.readline())


def await_listener(server):
    deadline = time.monotonic() + TIMEOUT
    output = bytearray()
    with selectors.DefaultSelector() as watch:
        watch.register(server.stdout, selectors.EVENT_READ)
        while watch.select(max(0, deadline - time.monotonic())):
            chunk = os.read(server.stdout.fileno(), 4096)
            if not chunk:
                break
            output.extend(chunk)
            if b"ACCEPT" in output.splitlines():
                return
    raise RuntimeError(f"OpenSSL did not start listening: {output!r}")


def run_interop(kizu, openssl):
    version = subprocess.check_output([openssl, "version"], text=True).strip()
    match = re.match(r"OpenSSL (\d+)\.(\d+)", version)
    if not match or tuple(map(int, match.groups())) < (3, 5):
        print(f"SKIP: {version} lacks required OpenSSL 3.5+ support")
        return
    print(version, flush=True)
    env = {**os.environ, "KIZU_LIB_DIR": str(ROOT / "lib/kizu")}
    with tempfile.TemporaryDirectory() as directory:
        peer = Path(directory) / "peer"
        subprocess.run(
            [kizu, "build", "--target", "native", "-o", peer, ROOT / "tests/tls-interop/peer.kizu"],
            check=True, env=env, timeout=TIMEOUT,
        )
        options = ["-tls1_3", "-groups", GROUP]
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
        address = f"127.0.0.1:{port}"
        with subprocess.Popen(
            [openssl, "s_server", *options, "-accept", address, "-cert", CERT, "-key", KEY, "-www", "-naccept", "1"],
            stdout=subprocess.PIPE,
        ) as server:
            try:
                await_listener(server)
                client = subprocess.check_output(
                    [peer, "client", CERT, address], timeout=TIMEOUT, text=True,
                )
                if client.strip() != GROUP:
                    raise RuntimeError(f"unexpected Kizu client output: {client!r}")
            finally:
                if server.poll() is None:
                    server.kill()
        print(f"Kizu client / OpenSSL server negotiated {GROUP} and exchanged HTTP data")

        with subprocess.Popen(
            [peer, "server", CERT, KEY], stdout=subprocess.PIPE, text=True,
        ) as server:
            try:
                port = read_port(server)
                client = subprocess.check_output(
                    [openssl, "s_client", *options, "-connect", f"127.0.0.1:{port}",
                     "-servername", "localhost", "-verify_hostname", "localhost",
                     "-verify_return_error", "-attime", "1893456000", "-CAfile", CERT, "-quiet"],
                    input="ping", text=True, timeout=TIMEOUT,
                )
                group, _ = server.communicate(timeout=TIMEOUT)
                if server.returncode or client != "pong" or group.strip() != GROUP:
                    raise RuntimeError(f"unexpected OpenSSL / Kizu exchange: {client!r}, {group!r}")
            finally:
                if server.poll() is None:
                    server.kill()
        print(f"OpenSSL client / Kizu server negotiated {GROUP} and exchanged ping/pong")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kizu")
    parser.add_argument("--openssl", default="openssl")
    args = parser.parse_args()
    executable = shutil.which(args.openssl)
    if executable is None:
        print("SKIP: OpenSSL is unavailable")
        return
    run_interop(args.kizu, executable)


if __name__ == "__main__":
    main()
