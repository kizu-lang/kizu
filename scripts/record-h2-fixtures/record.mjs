import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { readFile, writeFile } from 'node:fs/promises';
import http2 from 'node:http2';
import https from 'node:https';
import net from 'node:net';
import tls from 'node:tls';

const fixtures = new URL('../../examples/fixtures/h2/', import.meta.url);
const certificates = new URL('../../examples/fixtures/tls/', import.meta.url);
const cert = await readFile(new URL('localhost-p256.pem', certificates));
const key = await readFile(new URL('localhost-p256.key.pem', certificates));
const timeout = setTimeout(() => {
  console.error('Fixture recording timed out');
  process.exit(1);
}, 10000);

async function listen(server) {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return server.address().port;
}

async function save(name, request, response) {
  const header = '# kizu HTTP wire trace 1\n# peer: ' + name + '\n';
  const lines = '> ' + request.toString('hex') + '\n< ' + response.toString('hex') + '\n';
  const digest = createHash('sha256').update(header + lines).digest('hex');
  await writeFile(new URL(name + '.trace', fixtures), header + '# sha256: ' + digest + '\n' + lines);
}

function exchangeFrames(chunks, prefaceLength) {
  const bytes = Buffer.concat(chunks);
  let offset = prefaceLength;
  while (offset + 9 <= bytes.length) {
    const end = offset + 9 + bytes.readUIntBE(offset, 3);
    if (bytes[offset + 3] === 7 || end > bytes.length) break;
    offset = end;
  }
  return bytes.subarray(0, offset);
}

const h2Server = http2.createServer();
const h2Port = await listen(h2Server);
h2Server.on('stream', (stream) => {
  stream.resume();
  stream.on('end', () => {
    stream.respond({ ':status': 201, 'content-type': 'text/plain', date: 'Thu, 01 Jan 1970 00:00:00 GMT' }, { waitForTrailers: true });
    stream.on('wantTrailers', () => stream.sendTrailers({ 'x-end': 'response' }));
    stream.end('node response');
  });
});
const sent = [];
const received = [];
const relay = net.createServer((client) => {
  const server = net.connect(h2Port, '127.0.0.1');
  client.on('data', (chunk) => sent.push(chunk));
  server.on('data', (chunk) => received.push(chunk));
  client.pipe(server).pipe(client);
});
const relayPort = await listen(relay);
const session = http2.connect('http://127.0.0.1:' + relayPort);
const stream = session.request({
  ':method': 'POST', ':path': '/fixtures', ':authority': 'localhost'
}, { waitForTrailers: true });
stream.on('wantTrailers', () => stream.sendTrailers({ 'x-end': 'request' }));
stream.resume();
stream.end('node request');
await once(stream, 'end');
session.close();
await once(session, "close");
relay.close();
h2Server.close();
await save('node-http2', exchangeFrames(sent, 24), exchangeFrames(received, 0));

const h1 = https.createServer({ cert, key, minVersion: 'TLSv1.3', ALPNProtocols: ['http/1.1'] }, (request, response) => {
  response.sendDate = false;
  response.setHeader('Content-Length', 13);
  response.end('node response');
});
const h1Port = await listen(h1);
const h1Request = Buffer.from('GET /fixtures HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n');
const h1Chunks = [];
const secure = tls.connect({
  host: '127.0.0.1', port: h1Port, servername: 'localhost', ca: cert, ALPNProtocols: ['h2', 'http/1.1']
});
secure.on('data', (chunk) => h1Chunks.push(chunk));
await once(secure, 'secureConnect');
if (secure.alpnProtocol !== 'http/1.1') throw new Error('Expected HTTP/1.1 ALPN');
secure.write(h1Request);
await once(secure, 'end');
h1.close();
await save('node-https', h1Request, Buffer.concat(h1Chunks));
clearTimeout(timeout);
