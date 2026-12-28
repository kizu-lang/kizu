import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, relative, resolve } from 'node:path';
import { performance } from 'node:perf_hooks';
import { brotliCompressSync, constants, gzipSync } from 'node:zlib';

import { instantiateKizu } from '../lib/kizu/browser/app.mjs';

const compiler = resolve(process.argv[2]);
const extraBuildArgs = process.argv.slice(3);
const label = extraBuildArgs.length > 0 ? `Wasm compiler (${extraBuildArgs.join(' ')})` : 'Wasm compiler';
const programs = [
  'examples/hello.kizu',
  'examples/tour/basics.kizu',
  'examples/region_return_and_multi.kizu',
  'examples/arena_record_copy_outlives_borrow.kizu',
  'examples/http_websocket_sans_io.kizu',
  'tests/fixtures/wasm/deep_recursion.kizu',
];
const invalid = 'fn main() -> void {\n    let x: i64 = "text";\n}\n';
const encoder = new TextEncoder();
const decoder = new TextDecoder();
const tmp = mkdtempSync(join(tmpdir(), 'kizu-wasm-compiler-'));

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

async function run(bytes) {
  let output = '';
  const program = await instantiateKizu(bytes, {
    write(_stream, chunk) {
      output += decoder.decode(chunk);
      return true;
    },
  });
  program.start();
  return output;
}

try {
  const wasmPath = join(tmp, 'compiler.wasm');
  const build = spawnSync(compiler, ['build', '--target', 'wasm32-browser', '--emit', 'wasm', ...extraBuildArgs, '-o', wasmPath, 'compiler'],
    { encoding: 'utf8' });
  assert.equal(build.status, 0, build.stderr);
  assert.equal(build.stderr, '');
  const wasm = readFileSync(wasmPath);

  let inputs = [];
  let emitted = null;
  let diagnostic = null;
  const host = {
    input_length: (_context, slot) => inputs[slot].length,
    read_input: (context, slot, pointer, length) => context.writeBytes(pointer, inputs[slot].subarray(0, length)),
    emit_wasm: (context, pointer, length) => { emitted = context.readBytes(pointer, length).slice(); },
    emit_diagnostic: (context, line, column, pointer, length) => {
      diagnostic = { line, column, text: decoder.decode(context.readBytes(pointer, length)) };
    },
  };
  const hosted = await instantiateKizu(wasm, { write: () => true, host });

  const stdRoot = 'lib/kizu/std';
  const stdFiles = [join(stdRoot, 'kizu.toml'), ...files(join(stdRoot, 'src')).filter((path) => !path.endsWith('_test.kizu'))];
  const stdInputs = stdFiles.flatMap((path) => [encoder.encode(join('std', relative(stdRoot, path))), readFileSync(path)]);
  inputs = stdInputs;
  const loadStart = performance.now();
  const std = hosted.exports.load_std(stdFiles.length);
  const loadMs = performance.now() - loadStart;
  assert.notEqual(std, 0, diagnostic?.text);

  function compile(path, source) {
    inputs = [encoder.encode(path), encoder.encode(source)];
    emitted = null;
    diagnostic = null;
    const start = performance.now();
    const status = hosted.exports.compile_input(std);
    return { status, ms: performance.now() - start };
  }

  const timings = [];
  for (const path of programs) {
    const result = compile(path, readFileSync(path, 'utf8'));
    assert.equal(result.status, 0, `${path}: ${diagnostic?.text}`);
    timings.push(`${path} ${result.ms.toFixed(1)} ms`);
    const nativePath = join(tmp, 'native.wasm');
    execFileSync(compiler, ['build', '--target', 'wasm32-browser', '--emit', 'wasm', '-o', nativePath, path]);
    const native = readFileSync(nativePath);
    assert.ok(Buffer.from(emitted).equals(native), `${path}: hosted and native builds differ`);
    assert.equal(await run(emitted), await run(native), path);
  }

  writeFileSync(join(tmp, 'bad.kizu'), invalid);
  const expected = spawnSync(compiler, ['check', '--target', 'wasm32-browser', 'bad.kizu'], { cwd: tmp, encoding: 'utf8' });
  assert.notEqual(expected.status, 0);
  assert.equal(compile('bad.kizu', invalid).status, 1);
  assert.deepEqual(diagnostic, { line: 2, column: 5, text: expected.stderr.trimEnd() });
  assert.equal(hosted.exports.check_input(std), 1);

  const hello = readFileSync(programs[0], 'utf8');
  compile(programs[0], hello);
  const settled = hosted.memory.buffer.byteLength;
  for (let round = 0; round < 6; round += 1) {
    assert.equal(compile(programs[0], hello).status, 0);
    assert.equal(hosted.memory.buffer.byteLength, settled, `compile ${round} grew memory`);
  }

  hosted.exports.release_std(std);
  inputs = stdInputs;
  const reloaded = hosted.exports.load_std(stdFiles.length);
  assert.notEqual(reloaded, 0, diagnostic?.text);
  inputs = [encoder.encode(programs[0]), encoder.encode(hello)];
  assert.equal(hosted.exports.check_input(reloaded), 0, diagnostic?.text);
  hosted.exports.release_std(reloaded);

  const gzip = gzipSync(wasm, { level: 9 }).length;
  const brotli = brotliCompressSync(wasm, { params: { [constants.BROTLI_PARAM_QUALITY]: 11 } }).length;
  console.log(`${label}: ${wasm.length} bytes, gzip -9 ${gzip}, brotli ${brotli}`);
  console.log(`${label}: std load ${loadMs.toFixed(1)} ms for ${stdFiles.length} files, memory ${settled} bytes`);
  for (const line of timings) console.log(`${label}: ${line}`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
