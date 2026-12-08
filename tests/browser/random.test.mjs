import assert from "node:assert/strict";
import { test } from "node:test";

import { instantiateKizu } from "../../lib/kizu/browser/app.mjs";

function name(value) {
  return [value.length, ...new TextEncoder().encode(value)];
}

function section(id, contents) {
  return [id, contents.length, ...contents];
}

const guest = Uint8Array.of(
  0, 97, 115, 109, 1, 0, 0, 0,
  ...section(1, [1, 0x60, 2, 0x7f, 0x7f, 1, 0x7f]),
  ...section(2, [1, ...name("kizu"), ...name("random"), 0, 0]),
  ...section(5, [1, 0, 2]),
  ...section(7, [2, ...name("memory"), 2, 0, ...name("kizu_start"), 0, 0]),
);

test("random fills its guest range in draws of at most 64 KiB", async () => {
  const calls = [];
  const cryptoDescriptor = Object.getOwnPropertyDescriptor(globalThis, "crypto");
  Object.defineProperty(globalThis, "crypto", {
    configurable: true,
    value: {
      getRandomValues(bytes) {
        assert.ok(bytes.length <= 65_536);
        calls.push(bytes.length);
        bytes.fill(calls.length);
      },
    },
  });
  try {
    const program = await instantiateKizu(guest, { write() {} });
    const random = program.exports.kizu_start;
    const memory = new Uint8Array(program.memory.buffer);
    assert.equal(random(5, 65_537), 0);
    assert.deepEqual(calls, [65_536, 1]);
    assert.equal(memory[4], 0);
    assert.ok(memory.subarray(5, 65_541).every((byte) => byte === 1));
    assert.equal(memory[65_541], 2);
    assert.equal(memory[65_542], 0);

    assert.throws(() => random(-1, 1), WebAssembly.RuntimeError);
    assert.throws(() => random(131_071, 2), WebAssembly.RuntimeError);
    assert.throws(() => random(0, -1), WebAssembly.RuntimeError);
    assert.equal(random(131_072, 0), 0);
    assert.deepEqual(calls, [65_536, 1]);
  } finally {
    if (cryptoDescriptor === undefined) delete globalThis.crypto;
    else Object.defineProperty(globalThis, "crypto", cryptoDescriptor);
  }
});
