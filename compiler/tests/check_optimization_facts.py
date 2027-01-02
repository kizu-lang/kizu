import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


VALID_STATES = {"emitted", "icf_alias", "removed", "external"}
VALID_EFFECTS = {"yes", "no", "unknown"}
VALID_PASS_STATUS = {"ran", "disabled", "not_applicable"}
VALID_OUTCOMES = {"applied", "rejected"}
PASS_ORDER = [
    "ir.inline",
    "ir.bounds",
    "ir.bounds_version",
    "ir.bounds_coalesce",
    "ir.loop_vectorize",
    "ir.slp",
    "direct.internal_abi",
    "direct.loop_vectorize",
    "direct.inline",
    "direct.div_hoist",
]


def run_kizu(kizu, args, cwd, env, expect_ok=True, expect_err=None):
    result = subprocess.run(
        [str(kizu), *map(str, args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    detail = f"{args!r}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    if expect_ok:
        assert result.returncode == 0, detail
    else:
        assert result.returncode != 0, detail
        if expect_err is not None:
            assert expect_err in result.stderr, detail
    return result


def validate_facts_schema(raw_bytes, expected_emit, expected_opt, expected_debug, expected_wasm=False):
    assert raw_bytes.endswith(b"\n") and not raw_bytes.endswith(b"\n\n"), "must end with single newline"
    text = raw_bytes.decode("utf-8")
    doc = json.loads(text)
    assert list(doc.keys()) == ["schema", "version", "target", "scope", "functions"]
    assert doc["schema"] == "kizu.optimization-facts"
    assert doc["version"] == 1
    assert doc["scope"] == "program"
    target = doc["target"]
    assert list(target.keys()) == ["triple", "cpu", "opt", "debug", "emit"]
    assert isinstance(target["triple"], str) and len(target["triple"]) > 0
    assert isinstance(target["cpu"], str) and len(target["cpu"]) > 0
    assert target["opt"] == expected_opt, target
    assert target["debug"] is expected_debug, target
    assert target["emit"] == expected_emit, target
    if expected_wasm:
        assert target["triple"].startswith("wasm32-"), target

    functions = doc["functions"]
    assert isinstance(functions, list) and len(functions) > 0
    sort_keys = []
    for fn in functions:
        assert list(fn.keys()) == [
            "name", "signature", "cpu", "state", "synthetic",
            "canonical", "code_bytes", "abi", "effects", "passes", "events",
        ]
        assert isinstance(fn["name"], str) and len(fn["name"]) > 0
        assert isinstance(fn["signature"], str)
        assert isinstance(fn["cpu"], str) and len(fn["cpu"]) > 0
        assert fn["state"] in VALID_STATES, fn
        assert isinstance(fn["synthetic"], bool)
        assert isinstance(fn["canonical"], str) and len(fn["canonical"]) > 0
        sort_keys.append((fn["name"].encode("utf-8"), fn["signature"].encode("utf-8"), fn["cpu"].encode("utf-8")))

        if fn["state"] == "icf_alias":
            assert fn["code_bytes"] == 0, fn
            assert fn["canonical"] != fn["name"], fn
        elif fn["state"] in ("removed", "external"):
            assert fn["code_bytes"] is None, fn
        elif expected_emit == "wat":
            assert fn["code_bytes"] is None, fn
        else:
            assert isinstance(fn["code_bytes"], int) and fn["code_bytes"] > 0, fn

        effects = fn["effects"]
        assert list(effects.keys()) == ["local", "reachable"]
        for scope in ("local", "reachable"):
            eff = effects[scope]
            assert list(eff.keys()) == ["allocation", "syscall", "unsafe"]
            for k in ("allocation", "syscall", "unsafe"):
                assert eff[k] in VALID_EFFECTS, (fn["name"], scope, eff)

        passes = fn["passes"]
        assert [p["pass"] for p in passes] == PASS_ORDER
        by_pass = {}
        for p in passes:
            assert list(p.keys()) == ["pass", "status", "reason", "candidates", "applied", "rejected"]
            assert p["status"] in VALID_PASS_STATUS, p
            if p["status"] == "ran":
                assert p["reason"] is None, p
                assert isinstance(p["candidates"], int) and p["candidates"] >= 0, p
                assert isinstance(p["applied"], int) and p["applied"] >= 0, p
                assert isinstance(p["rejected"], int) and p["rejected"] >= 0, p
                assert p["candidates"] == p["applied"] + p["rejected"], p
            else:
                assert isinstance(p["reason"], str) and len(p["reason"]) > 0, p
                assert p["candidates"] is None and p["applied"] is None and p["rejected"] is None, p
            by_pass[p["pass"]] = p

        event_counts = {name: [0, 0] for name in PASS_ORDER}
        for ev in fn["events"]:
            assert list(ev.keys()) == ["pass", "site", "outcome", "reason", "details"]
            assert ev["pass"] in event_counts, ev
            site = ev["site"]
            assert list(site.keys()) == ["block", "instruction", "ordinal"]
            assert all(isinstance(site[k], int) for k in ("block", "instruction", "ordinal"))
            assert ev["outcome"] in VALID_OUTCOMES, ev
            if ev["outcome"] == "applied":
                assert ev["reason"] is None, ev
                event_counts[ev["pass"]][0] += 1
            else:
                assert isinstance(ev["reason"], str) and len(ev["reason"]) > 0, ev
                event_counts[ev["pass"]][1] += 1
            assert isinstance(ev["details"], dict), ev

        for pname, (app, rej) in event_counts.items():
            p = by_pass[pname]
            if app + rej > 0:
                assert p["status"] == "ran", (fn["name"], pname, p)
                assert p["applied"] == app and p["rejected"] == rej, (fn["name"], pname, p, app, rej)

    assert sort_keys == sorted(sort_keys), "functions must be sorted by (name, signature, cpu) UTF-8"
    return doc


def find_fn(doc, name):
    for fn in doc["functions"]:
        if fn["name"] == name:
            return fn
    raise AssertionError(f"function {name!r} not found in {[f['name'] for f in doc['functions']]}")


def find_pass(fn, pass_name):
    for p in fn["passes"]:
        if p["pass"] == pass_name:
            return p
    raise AssertionError(f"pass {pass_name!r} not found")


def events_for(fn, pass_name, outcome=None):
    out = []
    for ev in fn["events"]:
        if ev["pass"] != pass_name:
            continue
        if outcome is not None and ev["outcome"] != outcome:
            continue
        out.append(ev)
    return out


def exercise_core_optimizations(kizu, root, base_env):
    cache_dir = root / "cache_opt"
    env = dict(base_env, KIZU_CACHE_DIR=str(cache_dir), KIZU_JOBS="2")

    prog = root / "opt_suite.kizu"
    prog.write_text(
        'import std::array;\n'
        'import std::mem;\n'
        'import std::process;\n'
        'struct Quad { a: i64, b: i64, c: i64, d: i64, }\n'
        'struct Vec4f { x: f32, y: f32, z: f32, w: f32, }\n'
        'extern "c" fn abs(x: i32) -> i32\n'
        'fn make_quad(x: i64, n: i64) -> Quad {\n'
        '    if n < -1000000 { return make_quad(x + 1, n + 1); }\n'
        '    var q = Quad { a: x + 1, b: x + 2, c: x + 3, d: x + 4 };\n'
        '    for 0..n |i| {\n'
        '        q.a = (q.a + (i * 3) ^ q.b) + 1;\n'
        '        q.b = (q.b + (i * 5) ^ q.c) + 2;\n'
        '        q.c = (q.c + (i * 7) ^ q.d) + 3;\n'
        '        q.d = (q.d + (i * 11) ^ q.a) + 4;\n'
        '    }\n'
        '    return q;\n'
        '}\n'
        'fn addr_taken_quad(x: i64, n: i64) -> Quad {\n'
        '    if n < -1000000 { return addr_taken_quad(x + 1, n + 1); }\n'
        '    var q = Quad { a: x, b: x + 1, c: x + 2, d: x + 3 };\n'
        '    for 0..n |i| {\n'
        '        q.a = q.a + i;\n'
        '        q.b = q.b + q.a;\n'
        '        q.c = q.c + q.b;\n'
        '        q.d = q.d + q.c;\n'
        '    }\n'
        '    return q;\n'
        '}\n'
        'fn addr_taken_quad_alt(x: i64, n: i64) -> Quad {\n'
        '    if n < -1000000 { return addr_taken_quad_alt(x + 2, n + 1); }\n'
        '    var q = Quad { a: x + 5, b: x + 6, c: x + 7, d: x + 8 };\n'
        '    for 0..n |i| {\n'
        '        q.a = q.a + i * 2;\n'
        '        q.b = q.b + q.a;\n'
        '        q.c = q.c + q.b;\n'
        '        q.d = q.d + q.c;\n'
        '    }\n'
        '    return q;\n'
        '}\n'
        'fn leaf_add(a: i64, b: i64) -> i64 { return a + b + 7; }\n'
        'fn rec_fib(n: i64) -> i64 {\n'
        '    if n <= 1 { return n; }\n'
        '    return rec_fib(n - 1) + rec_fib(n - 2);\n'
        '}\n'
        'fn call_indirect(f: fn(i64, i64) -> Quad, x: i64, n: i64) -> i64 {\n'
        '    if n < -1000000 { return call_indirect(f, x, n + 1); }\n'
        '    let q = f(x, n);\n'
        '    return q.a + q.b + q.c + q.d;\n'
        '}\n'
        'fn sum_i32(xs: []i32) -> i64 {\n'
        '    var total: i64 = 0;\n'
        '    for 0..mem::count<i32>(xs) |i| {\n'
        '        total = total + cast<i64>(xs[i]);\n'
        '    }\n'
        '    return total;\n'
        '}\n'
        'fn version_sum(xs: []i32, n: i64) -> i64 {\n'
        '    if n < -1000000 { return version_sum(xs, n + 1); }\n'
        '    var total: i64 = 0;\n'
        '    for 0..n |i| {\n'
        '        total = total + cast<i64>(xs[i]);\n'
        '    }\n'
        '    return total;\n'
        '}\n'
        'fn div_sum(xs: []u32, d: u32) -> u32 {\n'
        '    if d == 0 { return div_sum(xs, 1); }\n'
        '    var acc: u32 = 0;\n'
        '    for 0..mem::count<u32>(xs) |i| {\n'
        '        acc = acc + xs[i] / d + (xs[i] + 1) / d;\n'
        '    }\n'
        '    return acc;\n'
        '}\n'
        'fn slp_store4(var dst: []f32, src: []f32, gain: f32, bias: f32) -> void {\n'
        '    if mem::count<f32>(dst) < 4 or mem::count<f32>(src) < 4 { return; }\n'
        '    let s0 = src[0];\n'
        '    let s1 = src[1];\n'
        '    let s2 = src[2];\n'
        '    let s3 = src[3];\n'
        '    let r0 = ((s0 * gain + bias) * gain + bias) * gain + bias;\n'
        '    let r1 = ((s1 * gain + bias) * gain + bias) * gain + bias;\n'
        '    let r2 = ((s2 * gain + bias) * gain + bias) * gain + bias;\n'
        '    let r3 = ((s3 * gain + bias) * gain + bias) * gain + bias;\n'
        '    dst[0] = r0;\n'
        '    dst[1] = r1;\n'
        '    dst[2] = r2;\n'
        '    dst[3] = r3;\n'
        '}\n'
        'fn slp_reduce4(a: []i32, b: []i32, guard: i64) -> i32 {\n'
        '    if guard < -1000000 { return slp_reduce4(a, b, guard + 1); }\n'
        '    if mem::count<i32>(a) < 4 or mem::count<i32>(b) < 4 { return 0; }\n'
        '    let p0 = (a[0] * b[0] + a[0]) * 3;\n'
        '    let p1 = (a[1] * b[1] + a[1]) * 3;\n'
        '    let p2 = (a[2] * b[2] + a[2]) * 3;\n'
        '    let p3 = (a[3] * b[3] + a[3]) * 3;\n'
        '    return (p0 + p1) + (p2 + p3);\n'
        '}\n'
        'fn slp_struct4(a: Vec4f, b: Vec4f, gain: f32, guard: i64) -> Vec4f {\n'
        '    if guard < -1000000 { return slp_struct4(a, b, gain, guard + 1); }\n'
        '    let x0 = (a.x * gain + b.x) * gain + b.x;\n'
        '    let y0 = (a.y * gain + b.y) * gain + b.y;\n'
        '    let z0 = (a.z * gain + b.z) * gain + b.z;\n'
        '    let w0 = (a.w * gain + b.w) * gain + b.w;\n'
        '    let x1 = (x0 * gain + a.x) * gain + b.x;\n'
        '    let y1 = (y0 * gain + a.y) * gain + b.y;\n'
        '    let z1 = (z0 * gain + a.z) * gain + b.z;\n'
        '    let w1 = (w0 * gain + a.w) * gain + b.w;\n'
        '    return Vec4f { x: x1 * gain + x0, y: y1 * gain + y0, z: z1 * gain + z0, w: w1 * gain + w0 };\n'
        '}\n'
        'fn pure_leaf(x: i64, n: i64) -> i64 {\n'
        '    if n < -1000000 { return pure_leaf(x, n + 1); }\n'
        '    var acc = x;\n'
        '    for 0..n |i| { acc = (acc * 3 + i) ^ 17; }\n'
        '    return acc;\n'
        '}\n'
        'fn icf_dup_a(x: i64, n: i64) -> i64 {\n'
        '    if n < -1000000 { return icf_dup_a(x, n + 1); }\n'
        '    var acc = x + 19;\n'
        '    for 0..n |i| { acc = (acc ^ (i * 13)) + 5; }\n'
        '    return acc;\n'
        '}\n'
        'fn icf_dup_b(x: i64, n: i64) -> i64 {\n'
        '    if n < -1000000 { return icf_dup_b(x, n + 1); }\n'
        '    var acc = x + 19;\n'
        '    for 0..n |i| { acc = (acc ^ (i * 13)) + 5; }\n'
        '    return acc;\n'
        '}\n'
        'fn alloc_fn(n: i64) -> i64 {\n'
        '    if n < -1000000 { return alloc_fn(n + 1); }\n'
        '    region r(mem::page_backing()) {\n'
        '        var xs = array::new<i64>(var r);\n'
        '        for 0..n |i| { xs.push(var r, i); }\n'
        '        return xs.len();\n'
        '    }\n'
        '}\n'
        'fn unsafe_fn(p: ptr<const i32>, n: i64) -> i32 {\n'
        '    if n < -1000000 { return unsafe_fn(p, n + 1); }\n'
        '    return unsafe ptr_read(p) + cast<i32>(n);\n'
        '}\n'
        'fn ffi_fn(x: i32, n: i64) -> i32 {\n'
        '    if n < -1000000 { return ffi_fn(x, n + 1); }\n'
        '    return unsafe abs(x) + cast<i32>(n);\n'
        '}\n'
        'fn print_fn(x: i64) -> void {\n'
        '    if x < -1000000 { print_fn(x + 1); return; }\n'
        '    if x == 123456789 { print("hit"); }\n'
        '}\n'
        'fn dead_helper(x: i64) -> i64 { return x + 42; }\n'
        'fn main() -> void {\n'
        '    let n = process::arg_count() + 8;\n'
        '    var a = [8]i32{ 1, 2, 3, 4, 5, 6, 7, 8 };\n'
        '    var b = [8]i32{ 8, 7, 6, 5, 4, 3, 2, 1 };\n'
        '    var fa = [8]f32{};\n'
        '    for 0..8 |i| { fa[i] = cast<f32>(i + n); }\n'
        '    var fdst = [8]f32{};\n'
        '    var u = [8]u32{ 11, 22, 33, 44, 55, 66, 77, 88 };\n'
        '    { var fdst_s = fdst.as_mut_slice(); slp_store4(var fdst_s, fa.as_slice(), cast<f32>(n) + 1.5, 0.25); }\n'
        '    let sv = slp_struct4(Vec4f { x: fdst[0], y: fdst[1], z: fdst[2], w: fdst[3] }, Vec4f { x: 1.0, y: 2.0, z: 3.0, w: 4.0 }, 2.0, n);\n'
        '    let sr = cast<i64>(slp_reduce4(a.as_slice(), b.as_slice(), n));\n'
        '    let q1 = make_quad(leaf_add(cast<i64>(sv.x) + sr, cast<i64>(sv.w)), n);\n'
        '    var f: fn(i64, i64) -> Quad = addr_taken_quad;\n'
        '    if n < -1000000 { f = addr_taken_quad_alt; }\n'
        '    let s1 = sum_i32(a.as_slice()) + sum_i32(b.as_slice());\n'
        '    let s2 = version_sum(a.as_slice(), n - 2);\n'
        '    let d = cast<i64>(div_sum(u.as_slice(), cast<u32>(n)));\n'
        '    let r = rec_fib(6);\n'
        '    let i1 = call_indirect(f, q1.a, n);\n'
        '    let p = pure_leaf(s1, n);\n'
        '    let ia = icf_dup_a(p, n);\n'
        '    let ib = icf_dup_b(p + 1, n);\n'
        '    let al = alloc_fn(n);\n'
        '    let uv = cast<i64>(unsafe_fn(ptr_of(a.as_slice()), n));\n'
        '    let fv = cast<i64>(ffi_fn(cast<i32>(n), n));\n'
        '    print_fn(q1.d + s2 + d + r + i1 + ia + ib + al + uv + fv);\n'
        '}\n',
        encoding="utf-8",
    )

    (root / "plain_dir").mkdir()
    (root / "facts_dir").mkdir()
    (root / "warm_dir").mkdir()
    (root / "none_dir").mkdir()
    (root / "size_dir").mkdir()
    (root / "dbg_dir").mkdir()

    out_plain = root / "plain_dir" / "app"
    out_facts = root / "facts_dir" / "app"
    out_warm = root / "warm_dir" / "app"
    facts_opt_cold = root / "opt_cold.json"
    facts_opt_warm = root / "opt_warm.json"
    facts_none = root / "none.json"
    facts_size = root / "size.json"
    facts_dbg = root / "dbg.json"

    r_plain = run_kizu(kizu, ["build", "--target", "native", "--opt", "-o", out_plain, prog], root, env)
    r_facts = run_kizu(kizu, ["build", "--target", "native", "--opt", f"--facts={facts_opt_cold}", "-o", out_facts, prog], root, env)
    assert out_plain.read_bytes() == out_facts.read_bytes(), "native --opt binary differs with --facts"
    assert r_plain.stdout.strip().endswith("app") and r_facts.stdout.strip().endswith("app")
    assert r_plain.stderr == r_facts.stderr

    run_kizu(kizu, ["build", "--target", "native", "--opt", f"--facts={facts_opt_warm}", "-o", out_warm, prog], root, env)
    assert facts_opt_cold.read_bytes() == facts_opt_warm.read_bytes(), "cold vs warm --opt facts.json mismatch"

    run_kizu(kizu, ["build", "--target", "native", f"--facts={facts_none}", "-o", root / "none_dir" / "app", prog], root, env)
    run_kizu(kizu, ["build", "--target", "native", "--opt=size", f"--facts={facts_size}", "-o", root / "size_dir" / "app", prog], root, env)
    run_kizu(kizu, ["build", "--target", "native", "-g", f"--facts={facts_dbg}", "-o", root / "dbg_dir" / "app", prog], root, env)

    doc_opt = validate_facts_schema(facts_opt_cold.read_bytes(), "exe", "speed", False)
    doc_none = validate_facts_schema(facts_none.read_bytes(), "exe", "none", False)
    doc_size = validate_facts_schema(facts_size.read_bytes(), "exe", "size", False)
    doc_dbg = validate_facts_schema(facts_dbg.read_bytes(), "exe", "none", True)

    assert facts_opt_cold.read_bytes() != facts_none.read_bytes(), "--opt and None facts must differ"

    fn_quad = find_fn(doc_opt, "make_quad")
    assert fn_quad["state"] == "emitted"
    assert fn_quad["abi"] is not None
    assert fn_quad["abi"]["eligible"] is True, fn_quad["abi"]
    assert fn_quad["abi"]["result"]["kind"] == "word_tuple", fn_quad["abi"]
    assert fn_quad["abi"]["result"]["words"] == 4, fn_quad["abi"]
    abi_app = events_for(fn_quad, "direct.internal_abi", "applied")
    assert any(
        ev["details"] == {"position": "return", "index": None, "kind": "word_tuple", "size": 32, "words": 4}
        for ev in abi_app
    ), abi_app

    fn_addr = find_fn(doc_opt, "addr_taken_quad")
    assert fn_addr["state"] == "emitted"
    assert fn_addr["abi"]["eligible"] is False, fn_addr["abi"]
    abi_rej = events_for(fn_addr, "direct.internal_abi", "rejected")
    assert any(ev["reason"] == "address_taken" for ev in abi_rej), abi_rej

    fn_quad_none = find_fn(doc_none, "make_quad")
    assert find_pass(fn_quad_none, "direct.internal_abi")["status"] == "disabled"
    assert find_pass(fn_quad_none, "direct.internal_abi")["reason"] == "opt_level"
    assert find_pass(fn_quad_none, "ir.slp")["status"] == "disabled"
    assert find_pass(fn_quad_none, "direct.div_hoist")["status"] == "disabled"
    assert find_pass(fn_quad_none, "ir.loop_vectorize")["status"] == "not_applicable"

    fn_quad_size = find_fn(doc_size, "make_quad")
    assert find_pass(fn_quad_size, "ir.slp")["status"] == "disabled"
    assert find_pass(fn_quad_size, "direct.div_hoist")["status"] == "disabled"
    assert find_pass(fn_quad_size, "direct.internal_abi")["status"] == "disabled"

    fn_quad_dbg = find_fn(doc_dbg, "make_quad")
    assert find_pass(fn_quad_dbg, "direct.internal_abi")["status"] == "disabled"
    assert find_pass(fn_quad_dbg, "direct.internal_abi")["reason"] == "debug_info"
    assert find_pass(fn_quad_dbg, "direct.inline")["status"] == "disabled"
    assert find_pass(fn_quad_dbg, "direct.inline")["reason"] == "debug_info"

    fn_main = find_fn(doc_opt, "main")
    inlined_callees = {ev["details"].get("callee") for ev in events_for(fn_main, "ir.inline", "applied")}
    assert "leaf_add" in inlined_callees, inlined_callees

    fn_rec = find_fn(doc_opt, "rec_fib")
    rec_rej = events_for(fn_rec, "ir.inline", "rejected")
    assert any(ev["reason"] == "recursive" for ev in rec_rej), rec_rej

    fn_ind = find_fn(doc_opt, "call_indirect")
    ind_rej = events_for(fn_ind, "ir.inline", "rejected") + events_for(fn_ind, "direct.inline", "rejected")
    assert any(ev["reason"] == "indirect" for ev in ind_rej), ind_rej

    all_vec_applied = [
        ev for fn in doc_opt["functions"]
        for ev in events_for(fn, "direct.loop_vectorize", "applied")
    ]
    assert any(ev["details"].get("kind") in ("simd", "simd_reduction", "packed_float") for ev in all_vec_applied), all_vec_applied
    for ev in all_vec_applied:
        assert ev["details"].get("kind") not in ("scalar_unroll", "scalar_lanes"), ev

    all_bce_removed = [
        ev for fn in doc_opt["functions"]
        for ev in events_for(fn, "ir.bounds", "applied")
        if ev["details"].get("kind") == "removed"
    ]
    assert len(all_bce_removed) >= 1, all_bce_removed

    all_versioned = [
        ev for fn in doc_opt["functions"]
        for ev in events_for(fn, "ir.bounds_version", "applied")
        if ev["details"].get("kind") == "versioned"
    ]
    assert len(all_versioned) >= 1, all_versioned

    all_slp_applied = [
        ev for fn in doc_opt["functions"]
        for ev in events_for(fn, "ir.slp", "applied")
    ]
    assert any(ev["details"].get("seed_kind") == "store" for ev in all_slp_applied), all_slp_applied
    assert any(ev["details"].get("seed_kind") == "struct" for ev in all_slp_applied), all_slp_applied
    assert any(ev["details"].get("seed_kind") == "reduction" for ev in all_slp_applied), all_slp_applied

    all_div_applied = [
        ev for fn in doc_opt["functions"]
        for ev in events_for(fn, "direct.div_hoist", "applied")
    ]
    assert any(
        ev["details"].get("divisors_hoisted", 0) >= 1 and ev["details"].get("divisions_rewritten", 0) >= 2
        for ev in all_div_applied
    ), all_div_applied

    fn_dead = find_fn(doc_opt, "dead_helper")
    assert fn_dead["state"] == "removed" and fn_dead["code_bytes"] is None

    fn_pure = find_fn(doc_opt, "pure_leaf")
    assert fn_pure["effects"]["reachable"] == {"allocation": "no", "syscall": "no", "unsafe": "no"}, fn_pure["effects"]
    fn_alloc = find_fn(doc_opt, "alloc_fn")
    assert fn_alloc["effects"]["reachable"]["allocation"] == "yes", fn_alloc["effects"]
    fn_unsafe = find_fn(doc_opt, "unsafe_fn")
    assert fn_unsafe["effects"]["reachable"]["unsafe"] == "yes", fn_unsafe["effects"]
    fn_ffi = find_fn(doc_opt, "ffi_fn")
    assert fn_ffi["effects"]["reachable"]["syscall"] == "unknown", fn_ffi["effects"]
    fn_print = find_fn(doc_opt, "print_fn")
    assert fn_print["effects"]["reachable"]["syscall"] == "yes", fn_print["effects"]

    fn_ia = find_fn(doc_opt, "icf_dup_a")
    fn_ib = find_fn(doc_opt, "icf_dup_b")
    aliases = [f for f in (fn_ia, fn_ib) if f["state"] == "icf_alias"]
    emitted_icf = [f for f in (fn_ia, fn_ib) if f["state"] == "emitted"]
    assert len(aliases) == 1 and len(emitted_icf) == 1, (fn_ia, fn_ib)
    assert aliases[0]["code_bytes"] == 0
    assert aliases[0]["canonical"] == emitted_icf[0]["name"]
    assert aliases[0]["effects"]["reachable"] == emitted_icf[0]["effects"]["reachable"]


def exercise_obj_and_wasm(kizu, root, base_env):
    env = dict(base_env, KIZU_CACHE_DIR=str(root / "cache_targets"), KIZU_JOBS="2")

    obj_src = root / "lib_obj.kizu"
    obj_src.write_text(
        'fn helper(x: i64) -> i64 { return x * 5 + 3; }\n'
        'export "c" fn entry_add(a: i64, b: i64) -> i64 { return helper(a) + b; }\n',
        encoding="utf-8",
    )
    if os.name != "nt":
        obj_plain = root / "lib_plain.o"
        obj_facts = root / "lib_facts.o"
        f_obj = root / "obj_facts.json"
        run_kizu(kizu, ["build", "--target", "native", "--opt", "--emit", "obj", "-o", obj_plain, obj_src], root, env)
        run_kizu(kizu, ["build", "--target", "native", "--opt", "--emit", "obj", f"--facts={f_obj}", "-o", obj_facts, obj_src], root, env)
        assert obj_plain.read_bytes() == obj_facts.read_bytes(), "--emit obj binary mismatch"
        doc_obj = validate_facts_schema(f_obj.read_bytes(), "obj", "speed", False)
        fn_exp = find_fn(doc_obj, "entry_add")
        assert fn_exp["state"] == "emitted" and fn_exp["code_bytes"] > 0
        assert any(ev["reason"] == "exported" for ev in events_for(fn_exp, "direct.internal_abi", "rejected"))

    uobj_plain = root / "u_plain.o"
    uobj_facts = root / "u_facts.o"
    f_uobj = root / "uobj_facts.json"
    run_kizu(kizu, ["build", "--target", "native", "--opt", "--emit", "unit-obj", "-o", uobj_plain, obj_src], root, env)
    run_kizu(kizu, ["build", "--target", "native", "--opt", "--emit", "unit-obj", f"--facts={f_uobj}", "-o", uobj_facts, obj_src], root, env)
    assert uobj_plain.read_bytes() == uobj_facts.read_bytes(), "--emit unit-obj binary mismatch"
    doc_uobj = validate_facts_schema(f_uobj.read_bytes(), "unit-obj", "speed", False)
    fn_uexp = find_fn(doc_uobj, "entry_add")
    assert fn_uexp["state"] == "emitted" and fn_uexp["code_bytes"] > 0
    assert any(ev["reason"] == "exported" for ev in events_for(fn_uexp, "direct.internal_abi", "rejected"))

    wasm_src = root / "wasm_vec.kizu"
    wasm_src.write_text(
        'import std::mem;\n'
        'fn vec_add(var dst: []f32, a: []f32, b: []f32) -> void {\n'
        '    let n = mem::count<f32>(dst);\n'
        '    for 0..n |i| { dst[i] = a[i] + b[i]; }\n'
        '}\n'
        'fn main() -> void {\n'
        '    var a = [16]f32{ 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0 };\n'
        '    var b = [16]f32{ 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0 };\n'
        '    var c = [16]f32{};\n'
        '    { var c_s = c.as_mut_slice(); vec_add(var c_s, a.as_slice(), b.as_slice()); }\n'
        '    if c[0] < 0.0 { print("neg"); }\n'
        '}\n',
        encoding="utf-8",
    )
    w_plain = root / "app_plain.wasm"
    w_facts = root / "app_facts.wasm"
    f_wasm = root / "wasm_opt.json"
    f_wat = root / "wasm_wat.json"
    f_esm = root / "wasm_esm.json"
    run_kizu(kizu, ["build", "--target", "wasm32-wasi", "--opt", "--emit", "wasm", "-o", w_plain, wasm_src], root, env)
    run_kizu(kizu, ["build", "--target", "wasm32-wasi", "--opt", "--emit", "wasm", f"--facts={f_wasm}", "-o", w_facts, wasm_src], root, env)
    assert w_plain.read_bytes() == w_facts.read_bytes(), "wasm binary mismatch"
    doc_wasm = validate_facts_schema(f_wasm.read_bytes(), "wasm", "speed", False, expected_wasm=True)
    fn_wmain = find_fn(doc_wasm, "main")
    assert find_pass(fn_wmain, "ir.loop_vectorize")["status"] == "ran"
    assert find_pass(fn_wmain, "direct.loop_vectorize")["status"] == "not_applicable"

    run_kizu(kizu, ["build", "--target", "wasm32-wasi", "--opt", "--emit", "wat", f"--facts={f_wat}", "-o", root / "app.wat", wasm_src], root, env)
    validate_facts_schema(f_wat.read_bytes(), "wat", "speed", False, expected_wasm=True)

    esm_dir = root / "esm_out"
    run_kizu(kizu, ["build", "--target", "wasm32-browser", "--opt", "--emit", "esm", f"--facts={f_esm}", "-o", esm_dir, wasm_src], root, env)
    validate_facts_schema(f_esm.read_bytes(), "esm", "speed", False, expected_wasm=True)


def exercise_parallel_and_thresholds(kizu, root, base_env):
    for count in (23, 24, 25, 31, 32, 33):
        src = root / f"thresh_{count}.kizu"
        lines = []
        for i in range(count):
            lines.append(
                f'fn worker_{i:02d}(x: i64) -> i64 {{\n'
                f'    var acc = x + {i + 1};\n'
                f'    for 0..16 |j| {{ acc = (acc * 3 + j) ^ {i + 7}; }}\n'
                f'    return acc;\n'
                f'}}\n'
            )
        calls = " + ".join(f"worker_{i:02d}(x + {i})" for i in range(count))
        lines.append(
            f'fn main() -> void {{\n'
            f'    var x: i64 = 5;\n'
            f'    let total = {calls};\n'
            f'    if total == -999999 {{ print("z"); }}\n'
            f'}}\n'
        )
        src.write_text("".join(lines), encoding="utf-8")

        outputs = []
        facts_blobs = []
        job_counts = ("1", "2", "4") if count in (24, 32) else ("1", "4")
        for jobs in job_counts:
            cache_dir = root / f"cache_par_{count}_{jobs}"
            env = dict(base_env, KIZU_CACHE_DIR=str(cache_dir), KIZU_JOBS=jobs)
            out_obj = root / f"thresh_{count}_j{jobs}.o"
            out_facts = root / f"thresh_{count}_j{jobs}.json"
            run_kizu(kizu, ["build", "--target", "native", "--opt", "--emit", "unit-obj", f"--facts={out_facts}", "-o", out_obj, src], root, env)
            outputs.append(out_obj.read_bytes())
            facts_blobs.append(out_facts.read_bytes())

        for idx in range(1, len(outputs)):
            assert outputs[0] == outputs[idx], f"object diverged across KIZU_JOBS for count={count}"
            assert facts_blobs[0] == facts_blobs[idx], f"facts.json diverged across KIZU_JOBS for count={count}"
        if count in (24, 32):
            validate_facts_schema(facts_blobs[0], "unit-obj", "speed", False)
        if count == 24:
            dbg_cache = root / "cache_par_24_opt_dbg"
            dbg_env = dict(base_env, KIZU_CACHE_DIR=str(dbg_cache), KIZU_JOBS="2")
            dbg_obj_cold = root / "thresh_24_opt_dbg_cold.o"
            dbg_obj_warm = root / "thresh_24_opt_dbg_warm.o"
            dbg_f_cold = root / "thresh_24_opt_dbg_cold.json"
            dbg_f_warm = root / "thresh_24_opt_dbg_warm.json"
            run_kizu(kizu, ["build", "--target", "native", "--opt", "-g", "--emit", "unit-obj", f"--facts={dbg_f_cold}", "-o", dbg_obj_cold, src], root, dbg_env)
            run_kizu(kizu, ["build", "--target", "native", "--opt", "-g", "--emit", "unit-obj", f"--facts={dbg_f_warm}", "-o", dbg_obj_warm, src], root, dbg_env)
            assert dbg_obj_cold.read_bytes() == dbg_obj_warm.read_bytes(), "--opt -g cold vs warm object diverged"
            assert dbg_f_cold.read_bytes() == dbg_f_warm.read_bytes(), "--opt -g cold vs warm facts diverged"
            validate_facts_schema(dbg_f_cold.read_bytes(), "unit-obj", "speed", True)


def exercise_cache_edit_and_corruption(kizu, root, base_env):
    warm_cache = root / "cache_edit_warm"
    cold_cache = root / "cache_edit_cold"
    env_warm = dict(base_env, KIZU_CACHE_DIR=str(warm_cache), KIZU_JOBS="2")
    env_cold = dict(base_env, KIZU_CACHE_DIR=str(cold_cache), KIZU_JOBS="2")

    src = root / "editable.kizu"
    v1 = (
        'fn leaf(x: i64) -> i64 { return x * 2 + 1; }\n'
        'fn caller(x: i64) -> i64 {\n'
        '    var s = x;\n'
        '    for 0..16 |i| { s = s + leaf(i); }\n'
        '    return s;\n'
        '}\n'
        'fn main() -> void { if caller(3) == 0 { print("z"); } }\n'
    )
    v2 = v1.replace("x * 2 + 1", "x * 5 + 9")
    src.write_text(v1, encoding="utf-8")

    (root / "ed_a").mkdir()
    (root / "ed_b").mkdir()
    run_kizu(kizu, ["build", "--target", "native", "--opt", "-o", root / "ed_a" / "app", src], root, env_warm)
    f_warm_v1 = root / "ed_warm_v1.json"
    run_kizu(kizu, ["build", "--target", "native", "--opt", f"--facts={f_warm_v1}", "-o", root / "ed_b" / "app", src], root, env_warm)

    src.write_text(v2, encoding="utf-8")
    f_warm_v2 = root / "ed_warm_v2.json"
    f_cold_v2 = root / "ed_cold_v2.json"
    run_kizu(kizu, ["build", "--target", "native", "--opt", f"--facts={f_warm_v2}", "-o", root / "ed_a" / "app2", src], root, env_warm)
    run_kizu(kizu, ["build", "--target", "native", "--opt", f"--facts={f_cold_v2}", "-o", root / "ed_b" / "app2", src], root, env_cold)
    assert f_warm_v2.read_bytes() == f_cold_v2.read_bytes(), "incremental warm vs cold facts mismatch after edit"

    for p in warm_cache.rglob("*"):
        if p.is_file():
            p.write_bytes(b"CORRUPTED_CACHE_BYTES")
            break
    f_corrupt = root / "ed_corrupt_v2.json"
    run_kizu(kizu, ["build", "--target", "native", "--opt", f"--facts={f_corrupt}", "-o", root / "ed_a" / "app3", src], root, env_warm)
    assert f_corrupt.read_bytes() == f_cold_v2.read_bytes(), "corrupted cache recovery facts mismatch"


def exercise_errors_and_atomicity(kizu, root, base_env):
    cache_dir = root / "cache_err"
    env = dict(base_env, KIZU_CACHE_DIR=str(cache_dir), KIZU_JOBS="2")

    ok_src = root / "ok.kizu"
    ok_src.write_text('fn main() -> void { return; }\n', encoding="utf-8")
    bad_src = root / "bad.kizu"
    bad_src.write_text('fn main() -> void { let x: i64 = "nope"; }\n', encoding="utf-8")
    out_bin = root / "ok_app"

    run_kizu(kizu, ["build", "--target", "native", "--facts", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="--facts requires")
    run_kizu(kizu, ["build", "--target", "native", "--facts=", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="must not be empty")
    run_kizu(kizu, ["build", "--target", "native", "--facts=-", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="stdout")
    run_kizu(kizu, ["build", "--target", "native", "--facts=a.json", "--facts=b.json", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="duplicate --facts")

    run_kizu(kizu, ["build", "--target", "wasm32-wasi", "--facts=", ok_src], root, env, expect_ok=False, expect_err="must not be empty")
    run_kizu(kizu, ["build", "--target", "wasm32-wasi", "--facts=-", ok_src], root, env, expect_ok=False, expect_err="stdout")
    run_kizu(kizu, ["build", "--target", "wasm32-wasi", "--facts=a.json", "--facts=b.json", ok_src], root, env, expect_ok=False, expect_err="duplicate --facts")

    run_kizu(kizu, ["build", "--target", "metal", "--facts=m.json", ok_src], root, env, expect_ok=False, expect_err="only supported for native and wasm32")
    run_kizu(kizu, ["build", "--target", "aarch64-freestanding", "--facts=f.json", ok_src], root, env, expect_ok=False, expect_err="only supported for native and wasm32")

    run_kizu(kizu, ["build", "--target", "native", f"--facts={ok_src}", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="collides with input")
    run_kizu(kizu, ["build", "--target", "native", f"--facts={out_bin}", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="collides with output")
    run_kizu(kizu, ["build", "--target", "native", f"--facts={out_bin}.dwarf", "-g", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="collides with debug output")
    run_kizu(kizu, ["build", "--target", "native", f"--facts={cache_dir / 'inside.json'}", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="collides with cache")

    existing_dir = root / "is_a_dir"
    existing_dir.mkdir()
    run_kizu(kizu, ["build", "--target", "native", f"--facts={existing_dir}", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="directory")

    pkg_dir = root / "collide_pkg"
    (pkg_dir / "src").mkdir(parents=True)
    (pkg_dir / "kizu.toml").write_text('[package]\nname = "collide_pkg"\n', encoding="utf-8")
    (pkg_dir / "src" / "main.kizu").write_text('fn main() -> void { return; }\n', encoding="utf-8")
    run_kizu(kizu, ["build", "--target", "native", f"--facts={pkg_dir / 'kizu.toml'}", "-o", out_bin, pkg_dir], root, env, expect_ok=False, expect_err="collides")
    run_kizu(kizu, ["build", "--target", "native", f"--facts={pkg_dir / 'src' / 'main.kizu'}", "-o", out_bin, pkg_dir], root, env, expect_ok=False, expect_err="collides")
    assert (pkg_dir / "src" / "main.kizu").read_text(encoding="utf-8") == 'fn main() -> void { return; }\n'

    esm_out = root / "esm_collide"
    run_kizu(kizu, ["build", "--target", "wasm32-browser", "--emit", "esm", f"--facts={esm_out / 'facts.json'}", "-o", esm_out, ok_src], root, env, expect_ok=False, expect_err="collides")

    sentinel = b'{"keep": "existing"}\n'
    keep_facts = root / "keep_facts.json"
    keep_facts.write_bytes(sentinel)
    run_kizu(kizu, ["build", "--target", "native", f"--facts={keep_facts}", "-o", out_bin, bad_src], root, env, expect_ok=False)
    assert keep_facts.read_bytes() == sentinel, "compile failure overwrote existing facts.json"

    blocker_file = root / "not_a_dir"
    blocker_file.write_bytes(b"file\n")
    blocker_target = blocker_file / "facts.json"
    run_kizu(kizu, ["build", "--target", "native", f"--facts={blocker_target}", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="failed to write --facts")
    assert blocker_file.read_bytes() == b"file\n"

    if os.name != "nt":
        ro_dir = root / "ro_dir"
        ro_dir.mkdir()
        ro_target = ro_dir / "facts.json"
        os.chmod(ro_dir, stat.S_IRUSR | stat.S_IXUSR)
        try:
            run_kizu(kizu, ["build", "--target", "native", f"--facts={ro_target}", "-o", out_bin, ok_src], root, env, expect_ok=False, expect_err="failed to write --facts")
            assert not ro_target.exists()
            assert not list(ro_dir.glob(".kizu-facts-*.tmp"))
        finally:
            os.chmod(ro_dir, stat.S_IRWXU)


def main():
    kizu = Path(sys.argv[1]).resolve()
    base_env = dict(os.environ)
    base_env.setdefault("KIZU_LIB_DIR", str(Path("lib/kizu").resolve()))
    with tempfile.TemporaryDirectory(prefix="kizu-opt-facts-") as td:
        root = Path(td)
        exercise_core_optimizations(kizu, root, base_env)
        exercise_obj_and_wasm(kizu, root, base_env)
        exercise_parallel_and_thresholds(kizu, root, base_env)
        exercise_cache_edit_and_corruption(kizu, root, base_env)
        exercise_errors_and_atomicity(kizu, root, base_env)
    print("optimization-facts: ok")


if __name__ == "__main__":
    main()
