import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const [computePath, helloPath, churnPath, stdioErrorsPath] = process.argv.slice(2);
const compute = new WebAssembly.Module(readFileSync(computePath));
assert.deepEqual(WebAssembly.Module.imports(compute), []);
const computeInstance = new WebAssembly.Instance(compute);
assert.equal(computeInstance.exports.memory.buffer.byteLength, 2 * 65536);
assert.ok(new Uint8Array(computeInstance.exports.memory.buffer).every((byte) => byte === 0));
computeInstance.exports._start();

const hello = new WebAssembly.Module(readFileSync(helloPath));
for (const scenario of ["partial", "errno", "zero"]) {
  const output = [];
  const instance = new WebAssembly.Instance(hello, {
    wasi_snapshot_preview1: {
      fd_write(fd, iov, count, written) {
        assert.equal(fd, 1);
        assert.equal(count, 1);
        const memory = instance.exports.memory.buffer;
        const view = new DataView(memory);
        const start = view.getUint32(iov, true);
        const length = view.getUint32(iov + 4, true);
        if (scenario === "errno" && output.length > 0) return 29;
        const size = scenario === "zero" ? 0 : Math.min(length, 2);
        output.push(...new Uint8Array(memory, start, size));
        view.setUint32(written, size, true);
        return 0;
      },
    },
  });
  assert.equal(instance.exports.memory.buffer.byteLength, 2 * 65536);
  if (scenario === "partial") {
    instance.exports._start();
    assert.equal(Buffer.from(output).toString(), "hello, kizu\n");
  } else {
    assert.throws(() => instance.exports._start(), WebAssembly.RuntimeError);
    assert.equal(Buffer.from(output).toString(), scenario === "errno" ? "he" : "");
  }
}

const churn = new WebAssembly.Module(readFileSync(churnPath));
const churnInstance = new WebAssembly.Instance(churn, {
  wasi_snapshot_preview1: {
    fd_write() {
      throw new Error("Allocation churn assertion failed");
    },
    proc_exit(code) {
      throw new Error(`Allocation churn exited with status ${code}`);
    },
  },
});
churnInstance.exports._start();
assert.ok(churnInstance.exports.memory.buffer.byteLength <= 16 * 65536);

const stdioErrors = new WebAssembly.Module(readFileSync(stdioErrorsPath));
for (const [errno, expectedExit] of [[0, 0], [64, 10], [8, 11], [47, 11]]) {
  const writes = [];
  const exit = new Error("WASI process exited");
  const instance = new WebAssembly.Instance(stdioErrors, {
    wasi_snapshot_preview1: {
      fd_write(fd, iov, count, written) {
        assert.equal(count, 1);
        const view = new DataView(instance.exports.memory.buffer);
        const length = view.getUint32(iov + 4, true);
        writes.push([fd, length]);
        if (errno !== 0) return errno;
        view.setUint32(written, length, true);
        return 0;
      },
      proc_exit(code) {
        assert.equal(code, expectedExit);
        throw exit;
      },
    },
  });
  assert.throws(() => instance.exports._start(), (error) => error === exit);
  assert.deepEqual(writes, [[1, 5], [1, 16384], [2, 6]]);
}
