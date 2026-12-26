from . import engine as E
from . import lanes as L
from .engine import Unsupported, bits, op2, extract, zext, sext, ite

VECTOR_BITS = 512
KINDS = {0: "add", 1: "sub", 2: "and", 3: "or", 4: "xor", 5: "andnot", 6: "cmpeq", 7: "umin", 8: "umax",
         9: "mul", 10: "smin", 11: "smax", 12: "cmpgt", 13: "sad"}
REDUCE = {0: "add", 1: "xor", 2: "and", 3: "or"}
SHIFTS = {0: "sll", 1: "srl", 2: "sra"}
PACKED = ("PackedLoad", "PackedStore", "PackedZero", "PackedSplat", "PackedIBin", "PackedIBinMem", "PackedIShift",
          "PackedBitmask", "PackedMaskTest", "PackedShuffleB", "PackedConcat128", "PackedExtractHi128",
          "PackedSadZero", "PackedReduce", "PackedWiden", "PackedLoadWiden", "PackedStoreNarrow", "PackedSelect",
          "PackedSDot", "PackedUDot", "PackF64", "ExtractF64", "PackedLoadF64")
VVV = {"VAdd": "add", "VSub": "sub", "VAnd": "and", "VOrr": "or", "VEor": "xor", "VSMax": "smax", "VSMin": "smin",
       "VUMax": "umax", "VUMin": "umin", "VCmGt": "cmpgt", "VCmHi": "cmphi", "VCmEq": "cmpeq", "VCmGe": "cmpge",
       "VCmHs": "cmphs", "VBic": "andnot", "VCmTst": "cmtst"}
VSHIFTS = {"VShl": "sll", "VSShr": "sra", "VUShr": "srl"}
ARM_VECTOR = tuple(VVV) + tuple(VSHIFTS) + (
    "VZero", "VOnes", "VDup", "VIns", "VLdp", "VLdr", "VStr", "VBsl", "VBit", "VUMaxAcross", "VUMinAcross",
    "VUAddPairwise", "VXtl", "VXtl2", "VExt", "VToGpr", "VDupLane")


def is_vector(name):
    return name is not None and name[0] == "f" and name[1:].isdigit()


class MirSimd:
    def __init__(self, lifter):
        self.lifter = lifter
        self.arm = not lifter.x86

    def vreg(self, machine, state, name, total):
        value = state.regs.get(name)
        if value is None:
            value = machine.ctx.fresh(f"(_ BitVec {VECTOR_BITS})", f"{name}_")
            state.regs[name] = value
        return extract(total - 1, 0, value, VECTOR_BITS)

    def put(self, machine, state, name, value, total):
        value = zext(machine.ctx.bind(value, f"(_ BitVec {total})"), total, VECTOR_BITS)
        state.regs[name] = machine.ctx.bind(value, f"(_ BitVec {VECTOR_BITS})")

    def total(self, inst):
        vec = self.lifter.number(inst, "vec")
        return 8 * (vec if vec >= 16 else 16)

    def address(self, machine, state, program, inst, base, rm, disp_key, imm_key):
        lifter = self.lifter
        if "slot" not in inst.fields and rm not in (None, "zr"):
            shift = lifter.number(inst, disp_key)
            index = op2("bvshl", lifter.reg(state, rm), bits(shift, 64), 64)
            at = machine.ctx.add(lifter.reg(state, base), index)
            return machine.ctx.add(at, bits(lifter.number(inst, imm_key), 64))
        return lifter.address(machine, state, program, inst, base, lifter.number(inst, imm_key))

    def step(self, machine, program, state, path, inst):
        lifter = self.lifter
        op = inst.op
        if op not in PACKED:
            raise Unsupported("unimplemented_opcode", f"MIR {op}")
        rd = lifter.operand(inst, "rd")
        rn = lifter.operand(inst, "rn")
        rm = lifter.operand(inst, "rm")
        ra = lifter.operand(inst, "ra")
        width = lifter.width(inst)
        if op == "PackedLoad":
            at = self.address(machine, state, program, inst, rn, rm, "disp", "imm")
            self.put(machine, state, rd, lifter.load(machine, state, path, at, width), 8 * width)
            return
        if op == "PackedStore":
            at = self.address(machine, state, program, inst, rn, rm, "disp", "imm")
            lifter.store(machine, state, path, at, self.vreg(machine, state, rd, 8 * width), width)
            return
        if op == "PackedZero":
            self.put(machine, state, rd, bits(0, 8 * width), 8 * width)
            return
        if op == "PackedSplat":
            total = self.total(inst)
            scalar = extract(8 * width - 1, 0, lifter.reg(state, rn), 64)
            self.put(machine, state, rd, L.splat(scalar, total, 8 * width), total)
            return
        if op in ("PackedIBin", "PackedIBinMem"):
            total = self.total(inst)
            kind = KINDS.get(lifter.number(inst, "imm" if op == "PackedIBin" else "disp"))
            if kind is None or kind == "sad":
                raise Unsupported("unimplemented_opcode", f"MIR {op} kind {inst.fields}")
            a = self.vreg(machine, state, rn, total)
            if op == "PackedIBin":
                b = self.vreg(machine, state, rm, total)
            else:
                at = lifter.address(machine, state, program, inst, rm, lifter.number(inst, "imm"))
                b = lifter.load(machine, state, path, at, total // 8)
            self.put(machine, state, rd, L.binary(kind, a, b, total, 8 * width), total)
            return
        if op == "PackedIShift":
            total = self.total(inst)
            kind = SHIFTS[lifter.number(inst, "disp")]
            amount = lifter.number(inst, "imm")
            self.put(machine, state, rd, L.shift(kind, self.vreg(machine, state, rn, total), amount, total, 8 * width),
                     total)
            return
        if op in ("PackedBitmask", "PackedMaskTest"):
            if op == "PackedMaskTest" and self.arm:
                source = self.vreg(machine, state, rn, 128)
                imm = lifter.number(inst, "imm")
                if imm == 2:
                    parts = L.split(source, 128, 16)
                    narrowed = [extract(11, 4, part, 16) for part in parts]
                    lifter.put(machine, state, rd, machine.ctx.bind(L.join(narrowed)))
                    return
                test = "bvult" if imm == 1 else "bvugt"
                lanes = L.split(source, 128, 8)
                best = lanes[0]
                for item in lanes[1:]:
                    best = machine.ctx.bind(ite(f"({test} {item} {best})", item, best), "(_ BitVec 8)")
                lifter.put(machine, state, rd, machine.ctx.bind(zext(best, 8, 64)))
                return
            total = 8 * width
            source = self.vreg(machine, state, rn, total)
            mask = zext(L.bitmask(source, total, 8), total // 8, 64)
            if op == "PackedMaskTest" and lifter.number(inst, "imm") == 1:
                mask = E.bool_bv(op2("=", mask, bits((1 << (total // 8)) - 1, 64), 64))
            lifter.put(machine, state, rd, machine.ctx.bind(mask))
            return
        if op == "PackedShuffleB":
            total = self.total(inst)
            table = self.vreg(machine, state, rn, total)
            index = self.vreg(machine, state, rm, total)
            if self.arm:
                value = L.table_lookup(table, index, total)
            else:
                value = L.shuffle_bytes(table, index, total)
            self.put(machine, state, rd, value, total)
            return
        if op == "PackedConcat128":
            low = self.vreg(machine, state, rn, 128)
            high = self.vreg(machine, state, rm, 128)
            self.put(machine, state, rd, E.concat(high, low), 256)
            return
        if op == "PackedExtractHi128":
            source = self.vreg(machine, state, rn, 256)
            self.put(machine, state, rd, extract(255, 128, source), 128)
            return
        if op == "PackedSadZero":
            total = 8 * width
            value = L.sad(self.vreg(machine, state, rn, total), bits(0, total), total)
            self.put(machine, state, rd, value, total)
            return
        if op == "PackedReduce":
            total = self.total(inst)
            kind = REDUCE[lifter.number(inst, "imm")]
            folded = L.reduce(kind, self.vreg(machine, state, rn, total), total, 8 * width)
            extend = sext if "signed" in inst.flags else zext
            lifter.put(machine, state, rd, machine.ctx.bind(extend(folded, 8 * width, 64)))
            return
        if op == "PackedWiden":
            total = self.total(inst)
            value = L.widen(self.vreg(machine, state, rn, total), total, 32, "signed" in inst.flags,
                            lifter.number(inst, "imm"))
            self.put(machine, state, rd, value, total)
            return
        if op == "PackedSelect":
            total = self.total(inst)
            mask = self.vreg(machine, state, rn, total)
            if rm == "frame":
                at = lifter.address(machine, state, program, inst, rm, lifter.number(inst, "disp"))
                on_true = lifter.load(machine, state, path, at, total // 8)
            else:
                on_true = self.vreg(machine, state, rm, total)
            on_false = self.vreg(machine, state, ra, total)
            self.put(machine, state, rd, L.select(mask, on_true, on_false, total), total)
            return
        if op in ("PackedSDot", "PackedUDot"):
            total = 8 * width
            acc = self.vreg(machine, state, ra, total) if ra is not None else None
            if rm == "frame":
                at = lifter.address(machine, state, program, inst, rm, lifter.number(inst, "disp"))
                b = lifter.load(machine, state, path, at, total // 8)
            else:
                b = self.vreg(machine, state, rm, total)
            a = self.vreg(machine, state, rn, total)
            value = L.dot4(acc, a, b, total, op == "PackedSDot", True)
            self.put(machine, state, rd, value, total)
            return
        raise Unsupported("float_arith", op)

    def arm_vector(self, machine, state, path, inst):
        lifter = self.lifter
        op = inst.op
        vec = lifter.number(inst, "vec")
        vd = f"f{vec % 256}"
        vn = f"f{(vec // 256) % 256}"
        vm = f"f{vec // 65536}"
        width = lifter.width(inst)
        lane = 8 * width
        rn = lifter.operand(inst, "rn")

        def get(name):
            return self.vreg(machine, state, name, 128)

        def put(value, total=128):
            self.put(machine, state, vd, value, total)

        if op in VVV:
            put(L.binary(VVV[op], get(vn), get(vm), 128, lane))
        elif op in ("VZero", "VOnes"):
            put(bits(0 if op == "VZero" else -1, 128))
        elif op == "VDup":
            put(L.splat(extract(lane - 1, 0, lifter.reg(state, rn), 64), 128, lane))
        elif op == "VIns":
            parts = L.split(get(vd), 128, lane)
            parts[lifter.number(inst, "imm")] = extract(lane - 1, 0, lifter.reg(state, rn), 64)
            put(L.join(parts))
        elif op == "VLdr":
            size = 8 if lifter.number(inst, "imm") == 8 else 16
            put(lifter.load(machine, state, path, lifter.reg(state, rn), size), 8 * size)
        elif op == "VStr":
            lifter.store(machine, state, path, lifter.reg(state, rn), get(vd), 16)
        elif op == "VLdp":
            base = op2("bvadd", lifter.reg(state, rn), bits(lifter.number(inst, "imm"), 64), 64)
            first = lifter.load(machine, state, path, base, 16)
            second = lifter.load(machine, state, path, op2("bvadd", base, bits(16, 64), 64), 16)
            put(first)
            self.put(machine, state, vn, second, 128)
        elif op == "VBsl":
            put(L.select(get(vd), get(vn), get(vm), 128))
        elif op == "VBit":
            put(L.select(get(vm), get(vn), get(vd), 128))
        elif op in ("VUMaxAcross", "VUMinAcross"):
            test = "bvugt" if op == "VUMaxAcross" else "bvult"
            lanes = L.split(get(vn), 128, lane)
            best = lanes[0]
            for item in lanes[1:]:
                best = machine.ctx.bind(ite(f"({test} {item} {best})", item, best), f"(_ BitVec {lane})")
            put(best, lane)
        elif op == "VUAddPairwise":
            lanes = L.split(get(vn), 128, lane)
            put(L.join([op2("bvadd", zext(lanes[2 * i], lane, 2 * lane), zext(lanes[2 * i + 1], lane, 2 * lane),
                            2 * lane) for i in range(len(lanes) // 2)]))
        elif op in ("VXtl", "VXtl2"):
            put(L.widen(get(vn), 128, lane, "signed" in inst.flags, 1 if op == "VXtl2" else 0))
        elif op in VSHIFTS:
            put(L.shift(VSHIFTS[op], get(vn), lifter.number(inst, "imm"), 128, lane))
        elif op == "VExt":
            source = get(vn)
            rotated = extract(127, 0, op2("bvlshr", E.concat(source, source), bits(8 * lifter.number(inst, "imm"), 256),
                                          256), 256)
            put(rotated)
        elif op == "VToGpr":
            low = extract(lane - 1, 0, get(vn), 128)
            value = sext(low, lane, 64) if "signed" in inst.flags else zext(low, lane, 64)
            lifter.put(machine, state, lifter.operand(inst, "rd"), machine.ctx.bind(value))
        elif op == "VDupLane":
            put(L.split(get(vn), 128, lane)[lifter.number(inst, "imm")], lane)
        else:
            raise Unsupported("unimplemented_opcode", f"MIR {op}")

    def move(self, machine, state, rd, rn, width):
        total = 8 * max(width, 16)
        self.put(machine, state, rd, self.vreg(machine, state, rn, total), total)
