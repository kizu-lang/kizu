import asyncio
from pathlib import Path
import socket
import sys
import tempfile
from aioquic.asyncio import QuicConnectionProtocol, connect, serve
from aioquic.h3.connection import H3_ALPN, H3Connection
from aioquic.h3.events import HeadersReceived, DataReceived
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.events import ProtocolNegotiated, ConnectionTerminated
import aioquic
import pylsqpack

class H3Protocol(QuicConnectionProtocol):
    def __init__(self, *args, handler=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.http = None
        self.handler = handler
        self.response = bytearray()
        self.status = None
        self.done = asyncio.get_running_loop().create_future()

    def quic_event_received(self, event):
        if isinstance(event, ProtocolNegotiated):
            self.http = H3Connection(self._quic)
        if isinstance(event, ConnectionTerminated) and not self.done.done():
            self.done.set_result(False)
        if self.http:
            for message in self.http.handle_event(event):
                if isinstance(message, HeadersReceived):
                    if self.handler:
                        self.handler(self, message)
                        continue
                    self.status = dict(message.headers).get(b':status')
                if isinstance(message, DataReceived):
                    self.response.extend(message.data)
                if getattr(message, 'stream_ended', False) and not self.done.done() and not self.handler:
                    self.done.set_result(True)

def response(protocol, event):
    if b':method' not in dict(event.headers):
        return
    protocol.http.send_headers(event.stream_id, [(b':status', b'200'), (b'content-length', b'12')])
    protocol.http.send_data(event.stream_id, b'aioquic peer', end_stream=True)
    protocol.transmit()

async def cli(*args):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 18)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    print(output.decode(), end='')
    if proc.returncode:
        raise RuntimeError(f'exit {proc.returncode}')

async def main(kizu):
    fixtures = Path("examples/fixtures/tls")
    with tempfile.TemporaryDirectory() as work:
        peer = str(Path(work) / "peer")
        await cli(kizu, "build", "--target", "native", "-o", peer, "scripts/interop-http3/peer.kizu")

        config = QuicConfiguration(is_client=False, alpn_protocols=H3_ALPN)
        config.load_cert_chain(fixtures / "localhost-p256.pem", fixtures / "localhost-p256.key.pem")
        host = socket.getaddrinfo("localhost", 0, type=socket.SOCK_DGRAM)[0][4][0]
        endpoint = await serve(
            host, 0, configuration=config,
            create_protocol=lambda *args, **kwargs: H3Protocol(*args, handler=response, **kwargs),
        )
        port = endpoint._transport.get_extra_info("sockname")[1]
        try:
            await cli(peer, "fetch", f"https://localhost:{port}/")
        finally:
            endpoint.close()

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        proc = await asyncio.create_subprocess_exec(peer, "serve", f"127.0.0.1:{port}")
        try:
            config = QuicConfiguration(is_client=True, alpn_protocols=H3_ALPN, server_name="localhost")
            config.load_verify_locations(cafile=fixtures / "localhost-p256.pem")
            async with asyncio.timeout(15):
                async with connect("127.0.0.1", port, configuration=config, create_protocol=H3Protocol) as client:
                    stream = client._quic.get_next_available_stream_id()
                    client.http.send_headers(stream, [
                        (b":method", b"GET"), (b":scheme", b"https"),
                        (b":authority", b"localhost"), (b":path", b"/"),
                    ], end_stream=True)
                    client.transmit()
                    assert await client.done
                    assert client.status == b"200"
                    assert client.response == b"Kizu peer"
                    print("aioquic client to Kizu server: HTTP/3 200 after Retry, exact body matched")
                assert await proc.wait() == 0
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


if __name__ == "__main__":
    print(f"aioquic {aioquic.__version__}, pylsqpack {pylsqpack.__version__}")
    asyncio.run(main(sys.argv[1]))
