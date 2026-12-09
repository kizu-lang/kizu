import collections
import hashlib
import http.server
import io
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading


def archive(files, *, format=tarfile.PAX_FORMAT, extra=None):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=format) as tar:
        directory = tarfile.TarInfo("release/")
        directory.type = tarfile.DIRTYPE
        tar.addfile(directory)
        for filename, text in files.items():
            payload = text.encode()
            item = tarfile.TarInfo(f"release/{filename}")
            item.size = len(payload)
            tar.addfile(item, io.BytesIO(payload))
        if extra is not None:
            tar.addfile(extra)
    payload = buffer.getvalue()
    return payload, hashlib.sha256(payload).hexdigest()


def manifest(name):
    return f'[package]\nname = "{name}"\n'


def remote(name, url, digest=None):
    pin = f'sha256 = "{digest}"\n' if digest is not None else ""
    return f'\n[dependencies.{name}]\nurl = "{url}"\n{pin}'


def long_windows_path(path):
    if os.name == "nt":
        return Path("\\\\?\\" + str(path))
    return path


def exercise(kizu, root, lib, windows_system_roots):
    ca, ca_key = root / "ca.pem", root / "ca-key.pem"
    cert, key, request = root / "leaf.pem", root / "leaf-key.pem", root / "leaf.csr"
    extensions = root / "leaf.conf"
    extensions.write_text("subjectAltName=DNS:localhost\nbasicConstraints=critical,CA:FALSE\n", encoding="ascii")
    commands = [
        ["req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "2",
         "-subj", "/CN=Kizu test CA", "-addext", "basicConstraints=critical,CA:TRUE",
         "-keyout", ca_key, "-out", ca],
        ["req", "-new", "-nodes", "-newkey", "rsa:2048", "-subj", "/CN=localhost",
         "-keyout", key, "-out", request],
        ["x509", "-req", "-in", request, "-CA", ca, "-CAkey", ca_key, "-set_serial", "1",
         "-days", "2", "-extfile", extensions, "-out", cert],
    ]
    for args in commands:
        subprocess.run(["openssl", *args], check=True, capture_output=True, timeout=20)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(cert, key)
    payloads, redirects = {}, {}
    requests = collections.Counter()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests[self.path] += 1
            if self.path in redirects:
                self.send_response(302)
                self.send_header("Location", redirects[self.path])
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path in payloads:
                payload = payloads[self.path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            else:
                self.send_error(404)

        def log_message(self, *args):
            pass

    cache = root / "cache"
    packages = cache / "packages"
    env = {**os.environ, "KIZU_LIB_DIR": str(lib), "KIZU_CACHE_DIR": str(cache), "KIZU_CA_CERT": str(ca)}
    app = root / "app"
    src = app / "src"
    src.mkdir(parents=True)
    main = src / "main.kizu"
    main.write_text("import geom::vec2;\nfn main() { print(vec2::value()); }\n", encoding="utf-8")
    (src / "main_test.kizu").write_text(
        'import geom::vec2;\nimport std::testing;\ntest "package use" { testing::expect(vec2::value() == 42); }\n',
        encoding="utf-8",
    )

    def configure(dependencies):
        (app / "kizu.toml").write_text(manifest("app") + dependencies, encoding="utf-8")

    def invoke(*args, error=None, output=None):
        result = subprocess.run(
            [str(kizu), *map(str, args)], cwd=root, env=env, capture_output=True, text=True, timeout=30,
        )
        detail = f"{args!r}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        if error is None:
            assert result.returncode == 0, detail
            if output is not None:
                assert result.stdout.strip() == output, detail
        else:
            assert result.returncode != 0 and error in result.stderr, detail
        return result

    def cached():
        return {entry.name for entry in packages.iterdir()} if packages.exists() else set()

    exe = root / ("app.exe" if os.name == "nt" else "output")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        port = server.server_address[1]
        base = f"https://localhost:{port}"
        redirects["/geom.tar.gz"] = "/release.tar.gz"
        redirects["/downgrade.tar.gz"] = f"http://localhost:{port}/release.tar.gz"
        redirects["/loop.tar.gz"] = "/loop.tar.gz"
        long_path = "data/" + "a" * 110 + "/" + "b" * 60
        payloads["/leaf.tar.gz"], leaf = archive(
            {"kizu.toml": manifest("leaf"), "src/value.kizu": "pub fn value() -> i64 { return 41; }\n",
             long_path: "GNU long name"},
            format=tarfile.GNU_FORMAT,
        )
        geom_files = {
            "kizu.toml": manifest("geom") + remote("leaf", base + "/leaf.tar.gz", leaf),
            "src/vec2/value.kizu": (
                "import geom::internal;\nimport leaf;\n"
                "pub fn value() -> i64 { return leaf::value() + internal::value(); }\n"
            ),
            "src/internal/value.kizu": "pub fn value() -> i64 { return 1; }\n",
            "src/unused/broken.kizu": "broken syntax is never loaded",
            long_path: "PAX long name",
        }
        payloads["/release.tar.gz"], geom = archive(geom_files)
        geom_url = base + "/geom.tar.gz"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            configure(remote("geom", geom_url))
            invoke("check", app, error="requires a pinned sha256; run 'kizu fetch' to compute it")
            assert not requests
            manifest_path = app / "kizu.toml"
            original = manifest_path.read_bytes().replace(b"\r\n", b"\n")
            original = original.replace(b"[dependencies.geom]\n", b"  [dependencies.geom] # preserve\n")
            original = original.replace(b"\n", b"\r\n")
            manifest_path.write_bytes(original)
            invoke("fetch", app, output=f'Pinned geom sha256 = "{geom}"')
            assert manifest_path.read_bytes() == original.replace(
                b"# preserve\r\n", f'# preserve\r\nsha256 = "{geom}"\r\n'.encode()
            )
            invoke("check", app)
            assert cached() == {geom, leaf}
            shutil.rmtree(long_windows_path(packages))
            requests.clear()

            configure(remote("geom", geom_url, "0" * 64))
            original = manifest_path.read_bytes()
            invoke("fetch", app, error=f"expected {'0' * 64}, actual {geom}")
            assert manifest_path.read_bytes() == original
            assert not cached()

            configure(remote("geom", base + "/downgrade.tar.gz", geom))
            count = requests["/release.tar.gz"]
            invoke("fetch", app, error="refused a non-HTTPS")
            assert requests["/release.tar.gz"] == count
            assert not cached()

            configure(remote("geom", base + "/loop.tar.gz", geom))
            invoke("fetch", app, error="exceeded five HTTPS redirects")
            assert requests["/loop.tar.gz"] == 6

            configure(remote("geom", f"https://127.0.0.1:{port}/release.tar.gz", geom))
            invoke("fetch", app, error="HTTPS download failed")
            assert requests["/release.tar.gz"] == count

            for path, kind, error in [
                ("../invalid", tarfile.REGTYPE, "unsafe path"),
                ("/invalid", tarfile.REGTYPE, "unsafe path"),
                ("release/link", tarfile.SYMTYPE, "unsupported entry type"),
                ("release/link", tarfile.LNKTYPE, "unsupported entry type"),
            ]:
                extra = tarfile.TarInfo(path)
                extra.type = kind
                payloads["/invalid.tar.gz"], invalid = archive(geom_files, extra=extra)
                configure(remote("geom", base + "/invalid.tar.gz", invalid))
                invoke("fetch", app, error=error)
                assert not cached()

            payloads["/truncated.tar.gz"] = payloads["/release.tar.gz"][:-8]
            truncated = hashlib.sha256(payloads["/truncated.tar.gz"]).hexdigest()
            configure(remote("geom", base + "/truncated.tar.gz", truncated))
            invoke("fetch", app, error="truncated gzip archive")
            assert not cached()

            packages.mkdir(parents=True, exist_ok=True)
            (packages / "outside").mkdir()
            outside_files = {
                **geom_files,
                "kizu.toml": manifest("geom") + '\n[dependencies.outside]\npath = "../outside"\n',
            }
            payloads["/outside.tar.gz"], outside = archive(outside_files)
            configure(remote("geom", base + "/outside.tar.gz", outside))
            invoke("fetch", app, error="must remain inside the remote package root")
            assert cached() == {"outside"}
            (packages / "outside").rmdir()

            configure(remote("geom", geom_url, geom))
            before = requests.copy()
            invoke("check", app, error="is not fetched; run 'kizu fetch'")
            invoke("build", "--target", "native", app, "-o", exe, error="is not fetched; run 'kizu fetch'")
            invoke("lint", app, error="is not fetched; run 'kizu fetch'")
            assert requests == before
            if windows_system_roots:
                store = ["certutil", "-f"]
                subprocess.run([*store, "-addstore", "Root", str(ca)], check=True, timeout=20)
                env.pop("KIZU_CA_CERT")
                env.pop("SSL_CERT_FILE", None)
                try:
                    invoke("fetch", app)
                finally:
                    thumbprint = hashlib.sha1(ssl.PEM_cert_to_DER_cert(ca.read_text())).hexdigest()
                    subprocess.run([*store, "-delstore", "Root", thumbprint], check=True, timeout=20)
            else:
                env["SSL_CERT_FILE"] = env.pop("KIZU_CA_CERT")
                invoke("fetch", app)
            assert cached() == {geom, leaf}
            assert long_windows_path(packages / geom / long_path).read_text() == "PAX long name"
            assert long_windows_path(packages / leaf / long_path).read_text() == "GNU long name"
            before = requests.copy()
            invoke("fetch", app)
            assert requests == before
        finally:
            server.shutdown()
            thread.join(timeout=10)

    invoke("fetch", app)
    invoke("build", "--target", "native", app, "-o", exe)
    result = subprocess.run([exe], capture_output=True, text=True, check=True, timeout=10)
    assert result.stdout.strip() == "42"
    invoke("run", app, output="42")
    invoke("check", app)
    invoke("test", app, output="test: ok")
    invoke("lint", app)
    main.write_text("import geom::internal;\nfn main() { print(internal::value()); }\n", encoding="utf-8")
    invoke("check", app, error="is internal to `geom`")
    print("remote packages: ok")


if __name__ == "__main__":
    kizu = Path(shutil.which(sys.argv[1]) or sys.argv[1]).resolve()
    lib = Path(os.environ.get("KIZU_LIB_DIR", "lib/kizu")).resolve()
    temp = Path(tempfile.mkdtemp(prefix="kizu-remote-packages-"))
    try:
        exercise(kizu, temp, lib, "--windows-system-roots" in sys.argv[2:])
    finally:
        shutil.rmtree(long_windows_path(temp))
