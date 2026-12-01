import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const compiler = process.argv[2];
const fixture = 'tests/fixtures/wasm/construction.kizu';
const tmp = mkdtempSync(join(tmpdir(), 'kizu-wasm-construction-'));
const big = 524_296;
const outer = big + 8;

function frames(wat) {
  const sizes = new Map();
  let name;
  for (const line of wat.split('\n')) {
    const header = /^  \(func \$([^\s)]+)/.exec(line);
    if (header) {
      name = header[1];
      sizes.set(name, 0);
    }
    const reserve = /^    \(global.set \$__stack_pointer \(i32.add \(local.get \$__kizu_frame\) \(i32.const (\d+)\)\)\)/.exec(line);
    if (reserve) sizes.set(name, Number(reserve[1]));
  }
  return sizes;
}

function fits(sizes, name, budget, mode, required = true) {
  const actual = sizes.get(name);
  if (!required && actual === undefined) return;
  assert.ok(actual !== undefined && actual <= budget,
    `${mode} ${name}: stack frame ${actual}, budget ${budget}`);
}

try {
  const wasiSource = join(tmp, 'construction.kizu');
  writeFileSync(wasiSource, readFileSync(fixture, 'utf8').replaceAll('export "browser" ', ''));
  const wasm = join(tmp, 'construction.wasm');
  for (const mode of ['debug', 'opt']) {
    const flags = mode === 'opt' ? ['--opt'] : [];
    const wat = execFileSync(compiler,
      ['build', '--target', 'wasm32-browser', '--emit', 'wat', ...flags, fixture], { encoding: 'utf8' });
    const sizes = frames(wat);
    for (const name of ['make_big', 'make_outer', 'fill_assign', 'fill_loop', 'pointer_assign']) {
      fits(sizes, name, 0, mode, mode === 'debug');
    }
    fits(sizes, 'by_value', outer, mode);
    fits(sizes, 'assign_at', 0, mode);
    fits(sizes, 'assign_scalar_at', 0, mode);
    fits(sizes, 'assign', big, mode);
    fits(sizes, 'reuse_slots', big, mode);

    execFileSync(compiler, ['build', '--target', 'wasm32-wasi', '--emit', 'wasm', '-o', wasm, ...flags, wasiSource]);
    const run = [
      'const { WASI } = require("node:wasi");',
      'const wasi = new WASI({ version: "preview1" });',
      'const binary = require("node:fs").readFileSync(process.argv[1]);',
      'wasi.start(new WebAssembly.Instance(new WebAssembly.Module(binary), { wasi_snapshot_preview1: wasi.wasiImport }));',
    ].join('\n');
    const output = execFileSync(process.execPath, ['--no-warnings', '-e', run, wasm], { encoding: 'utf8' });
    assert.equal(output.replaceAll('\r\n', '\n'), '11\n1\n19\n1\n0\n0\n37\n4\n10\n9\n5\n2\n1\n19\n23\n13\n17\n', mode);
  }
  console.log('Wasm aggregate construction frames and runtime output passed');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
