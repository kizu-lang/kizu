import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import http2 from 'node:http2';
import https from 'node:https';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const temp = await mkdtemp(path.join(os.tmpdir(), 'kizu-h2-'));
const executable = path.join(temp, process.platform === 'win32' ? 'interop.exe' : 'interop');
const fixture = new URL('../../examples/fixtures/tls/', import.meta.url);
const certPath = fileURLToPath(new URL('localhost-p256.pem', fixture));
const cert = await readFile(certPath);
const key = await readFile(new URL('localhost-p256.key.pem', fixture));
const payload = Buffer.from('0123456789abcdef'.repeat(12288));
const children = new Set();
const timeout = setTimeout(() => {
  console.error('HTTP interop timed out');
  for (const child of children) child.kill();
  process.exit(1);
}, 45000);

function run(command, args, capture = false) {
  const child = spawn(command, args, { stdio: ['ignore', capture ? 'pipe' : 'inherit', 'inherit'] });
  children.add(child);
  child.once('exit', () => children.delete(child));
  const exited = once(child, 'exit').then(([code, signal]) => {
    assert.equal(signal, null, command);
    assert.equal(code, 0, command);
  });
  exited.catch(() => {});
  return { child, exited };
}

async function listen(server) {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return server.address().port;
}

async function testKizuClient(protocol) {
  const tls = { cert, key, minVersion: 'TLSv1.3' };
  const server = protocol === 'http/1.1' ? https.createServer({ ...tls, ALPNProtocols: ['http/1.1'] })
    : protocol === 'h2' ? http2.createSecureServer(tls) : http2.createServer();
  const response = new Promise((resolve, reject) => {
    server.once('request', async (req, res) => {
      try {
        let bytes = 0;
        for await (const chunk of req) bytes += chunk.length;
        assert.equal(bytes, payload.length);
        if (protocol !== 'http/1.1') res.addTrailers({ 'x-end': 'node' });
        res.end(payload);
        resolve();
      } catch (err) {
        reject(err);
      }
    });
  });
  const port = await listen(server);
  const url = protocol === 'h2c' ? 'http://127.0.0.1:' : 'https://localhost:';
  try {
    await Promise.all([run(executable, ['client', url + port + '/echo', protocol]).exited, response]);
    console.log('Kizu client → Node ' + protocol + ' passed');
  } finally {
    server.close();
  }
}

async function kizuServer(protocol, workload) {
  const process = run(executable, ['server', protocol === 'h2' ? 'tls' : 'clear', workload], true);
  const output = readline.createInterface({ input: process.child.stdout });
  const [line] = await Promise.race([
    once(output, 'line'),
    process.exited.then(() => { throw new Error('Server exited before it announced its port'); })
  ]);
  const port = Number(line);
  assert(port > 0 && port <= 65535);
  return { ...process, port };
}

function request(session, requestPath, body = null) {
  return new Promise((resolve, reject) => {
    const stream = session.request({ ':method': body ? 'POST' : 'GET', ':path': requestPath }, { waitForTrailers: !!body });
    let status;
    let trailers;
    const bytes = [];
    stream.on('response', (headers) => { status = headers[':status']; });
    stream.on('trailers', (headers) => { trailers = headers; });
    stream.on('data', (chunk) => bytes.push(chunk));
    stream.on('error', reject);
    stream.on('close', () => resolve({ status, body: Buffer.concat(bytes), trailers, rstCode: stream.rstCode }));
    if (body) {
      stream.on('wantTrailers', () => stream.sendTrailers({ 'x-end': 'node' }));
    }
    stream.end(body);
  });
}

async function testNodeClient(protocol) {
  const server = await kizuServer(protocol, 'three');
  const origin = protocol === 'h2' ? 'https://localhost:' : 'http://127.0.0.1:';
  const session = http2.connect(origin + server.port, { ca: cert, minVersion: 'TLSv1.3' });
  const goaway = once(session, 'goaway');
  try {
    const [large, small, reset] = await Promise.all([
      request(session, '/echo', payload), request(session, '/small'), request(session, '/reset')
    ]);
    assert.equal(large.status, 200);
    assert.equal(large.body.length, payload.length);
    assert(large.body.equals(payload));
    assert.equal(large.trailers['x-end'], 'kizu');
    assert.equal(small.status, 200);
    assert.equal(small.body.toString(), 'kizu');
    assert.equal(reset.rstCode, http2.constants.NGHTTP2_CANCEL);
    const [code] = await goaway;
    assert.equal(code, http2.constants.NGHTTP2_NO_ERROR);
    await server.exited;
    console.log('Node client → Kizu ' + protocol + ' passed (3 streams, trailers, reset, GOAWAY)');
  } finally {
    session.destroy();
    server.child.kill();
  }
}

async function testCurl(protocol) {
  const server = await kizuServer(protocol, 'one');
  try {
    const args = ['--fail', '--silent', '--show-error', '--write-out', '\n%{http_version}'];
    if (protocol === 'h2') {
      args.push('--http2', '--cacert', certPath, 'https://localhost:' + server.port + '/small');
    } else {
      args.push('--http2-prior-knowledge', 'http://127.0.0.1:' + server.port + '/small');
    }
    const curl = run('curl', args, true);
    const body = [];
    curl.child.stdout.on('data', (chunk) => body.push(chunk));
    await Promise.all([curl.exited, server.exited]);
    assert.equal(Buffer.concat(body).toString(), 'kizu\n2');
    console.log('curl → Kizu ' + protocol + ' passed');
  } finally {
    server.child.kill();
  }
}

try {
  const compiler = process.argv[2];
  await run(compiler, ['build', '--target', 'native', '-o', executable, 'scripts/record-h2-fixtures/interop.kizu']).exited;
  await testKizuClient('h2c');
  await testKizuClient('h2');
  await testKizuClient('http/1.1');
  await testNodeClient('h2c');
  await testNodeClient('h2');
  const curl = run('curl', ['--version'], true);
  let version = '';
  curl.child.stdout.on('data', (chunk) => { version += chunk; });
  if (await curl.exited.then(() => version.includes(' HTTP2 '), () => false)) {
    await testCurl('h2c');
    await testCurl('h2');
  }
} finally {
  clearTimeout(timeout);
  for (const child of children) child.kill();
  await rm(temp, { recursive: true, force: true });
}
