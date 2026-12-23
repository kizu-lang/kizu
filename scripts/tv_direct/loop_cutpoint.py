import re
from dataclasses import dataclass
from types import SimpleNamespace

from . import engine as E
from . import lanes as L
from .engine import Unsupported, bits, and_, or_, not_, op2, extract, zext, sext
from .mir_simd import ARM_VECTOR
from .ssa import tv

FOLD_OPS = {"binary.+": "add", "binary.^": "xor", "binary.|": "or", "binary.&": "and"}
SHAPE_FAMILIES = ("iv", "ptrgt", "gt", "le", "ivmod", "ptr", "ptrmod", "sum", "ivlen", "sumlen", "base", "len", "lenoff", "arg", "splat")
VALUE_FAMILIES = ("acc", "accz", "accs", "fold")
LEN_OFFSETS = (1, 3, 7, 15, 31, 63)
PURE = ("const", "binary.", "unary.", "slice.len", "cast", "id", "ct.", "select", "phi")
STORES = ("Store", "PackedStore", "StoreIdx")
REGISTER = re.compile(r"\b([rf]\d+)\b")
HOUDINI_ROUNDS = 64
SEGMENT_BOUND = 8
MAX_STEPS = 64
CHECK_RLIMIT = 10_000_000
CHECK = "(check-sat-using (or-else qfbv smt))"
SIMPLIFY = "(check-sat-using (then (! simplify :som true :flat true) propagate-values solve-eqs (! simplify :som true :flat true)))"


@dataclass
class Pre:
    env: dict
    memory: dict


def is_one(defs, arg):
    name = arg[0]
    if not name.startswith("%"):
        return name == "1"
    found = defs.get(name)
    return found is not None and found.op == "const" and str(found.detail).strip() == "1"


class PreLoop:
    def __init__(self, case):
        self.case = case
        self.side = tv.Side(case.module, "c", SEGMENT_BOUND, case.shared)
        function = case.function
        self.function = function
        index, order, back, escaping, types = self.side.analyze(function)
        if not back:
            raise Unsupported("no_loop", "the source has no loop")
        if len(back) != 1:
            raise Unsupported("cutpoint", "the source needs exactly one natural loop")
        ((self.latch, self.header),) = back
        self.index, self.order, self.types, self.escaping = index, order, types, escaping
        block = function.blocks[index[self.header]]
        self.phis = [instr for instr in block.instrs if instr.op == "phi"]
        defs = {instr.result[0]: instr for b in function.blocks for instr in b.instrs if instr.result}
        self.iv = None
        for instr in self.phis:
            value = dict(instr.detail).get(self.latch)
            step = defs.get(value[0]) if value else None
            if step is not None and step.op == "binary.+" and step.args[0][0] == instr.result[0] and \
                    is_one(defs, step.args[1]) and types[instr.result[0]][:2] == ("int", 64):
                self.iv = instr.result[0]
        if self.iv is None:
            raise Unsupported("cutpoint", "the loop has no unit-step 64-bit induction variable")
        self.accumulators = [instr.result[0] for instr in self.phis
                             if instr.result[0] != self.iv and types[instr.result[0]][0] == "int"]
        self.folds = {}
        for instr in self.phis:
            name = instr.result[0]
            value = dict(instr.detail).get(self.latch)
            step = defs.get(value[0]) if value else None
            kind = FOLD_OPS.get(step.op) if step is not None else None
            if kind is not None and name != self.iv and name in (step.args[0][0], step.args[1][0]):
                self.folds[name] = kind
        if len(self.accumulators) + 1 != len(self.phis):
            raise Unsupported("cutpoint", "a loop-carried value is not an integer")
        rank = {label: position for position, label in enumerate(order)}
        before = [function.blocks[index[label]] for label in order if rank[label] < rank[self.header]]
        self.pure_entry = all(instr.op.startswith(PURE) for b in before for instr in b.instrs)

    def segment(self, start, env, memory, cond, skip_phis):
        side = self.side
        function = self.function
        types = self.types
        rank = {label: position for position, label in enumerate(self.order)}
        pending = {start: [(cond, env, memory, None)]}
        arrivals = []
        faults = []
        stuck = []
        returns = []
        ret_type = side.types.resolve(function.ret)
        for label in self.order:
            incoming = pending.pop(label, None)
            if not incoming:
                continue
            block = function.blocks[self.index[label]]
            reach = side.query.bind(or_(*[edge[0] for edge in incoming]), "Bool")
            if reach == "false":
                continue
            state = tv.State(side.merge_envs(incoming, types), side.merge_memories(incoming), reach, faults, stuck,
                             returns, ret_type)
            if not (label == start and skip_phis):
                for instr in block.instrs:
                    if instr.op == "phi":
                        state.env[instr.result[0]] = side.phi(instr, incoming, types[instr.result[0]])
            for instr in block.instrs:
                if instr.op != "phi":
                    side.instr(instr, state, types)
            term = block.terminator
            exits = dict(state.env)
            if term[0] == "return":
                returns.append((state.alive, side.operand(term[1], state.env, types), state.memory))
                continue
            if term[0] == "unreachable":
                faults.append(state.alive)
                continue
            if term[0] == "jump":
                targets = [(term[1], state.alive)]
            else:
                test = side.operand(term[1], state.env, types)
                targets = [(term[2], side.query.bind(and_(state.alive, test), "Bool")),
                           (term[3], side.query.bind(and_(state.alive, not_(test)), "Bool"))]
            for target, edge in targets:
                if edge == "false":
                    continue
                if target == self.header:
                    arrivals.append((edge, exits, state.memory, label))
                elif rank[target] <= rank[label]:
                    raise Unsupported("cutpoint", "the source loop nests another loop")
                else:
                    pending.setdefault(target, []).append((edge, exits, state.memory, label))
        result = SimpleNamespace(faults=or_(*faults), arrived="false", next=None, returned=or_(*[r[0] for r in returns]),
                                 value=None, memory=memory)
        if returns:
            value = returns[-1][1]
            mem = returns[-1][2]
            for alive, item, other in reversed(returns[:-1]):
                value = side.values.merge(alive, item, value, ret_type)
                mem = side.merge_memory(alive, other, mem)
            result.value = value
            result.memory = mem
        if arrivals:
            result.arrived = side.query.bind(or_(*[a[0] for a in arrivals]), "Bool")
            new_env = side.merge_envs(arrivals, types)
            for instr in self.phis:
                new_env[instr.result[0]] = side.phi(instr, arrivals, types[instr.result[0]])
            result.next = Pre(new_env, side.merge_memories(arrivals))
        return result

    def fresh(self, base_env, memory):
        env = dict(base_env)
        for instr in self.phis:
            name = instr.result[0]
            ty = self.types[name]
            env[name] = self.case.ctx.fresh(f"(_ BitVec {ty[1]})", "phi")
        return Pre(env, memory)

    def advance(self, pre, count):
        if count > MAX_STEPS:
            raise Unsupported("cutpoint", f"{count} source iterations per target iteration is past {MAX_STEPS}")
        alive = "true"
        traps = []
        early = []
        current = pre
        for _ in range(count):
            step = self.segment(self.header, current.env, current.memory, "true", True)
            traps.append(and_(alive, step.faults))
            early.append(and_(alive, step.returned))
            if step.next is None:
                return SimpleNamespace(alive="false", trap=or_(*traps), early=or_(*early), pre=current)
            alive = and_(alive, step.arrived)
            current = step.next
        return SimpleNamespace(alive=alive, trap=or_(*traps), early=or_(*early), pre=current)

    def finish(self, pre):
        step = self.segment(self.header, pre.env, pre.memory, "true", True)
        return step


class Checker:
    def __init__(self, solver, case):
        self.solver = solver
        self.lines = case.shared.query.lines
        self.constraints = [c for c in case.shared.inputs.constraints if c != "true"]
        self.command = CHECK
        self.sent = 0
        self.names = 0
        solver.fresh(rlimit=CHECK_RLIMIT)
        self.preamble = f"(set-option :rlimit {CHECK_RLIMIT})"

    def flush(self):
        if self.sent < len(self.lines):
            self.solver.send("\n".join(self.lines[self.sent:]))
            self.sent = len(self.lines)

    def check(self, facts, command=None):
        if self.solver.recycle():
            self.solver.send(self.preamble)
            self.sent = 0
        self.flush()
        solver = self.solver
        solver.send("(push 1)")
        for clause in self.constraints + facts:
            solver.send(f"(assert {clause})")
        solver.send(command or self.command)
        verdict, errors = solver.answer()
        if verdict == "unknown" and command is None:
            solver.send("(get-info :reason-unknown)")
            reason = "exited" if solver.dead else solver.process.stdout.readline().strip()
            self.pop()
            reason = errors or re.sub(r'^\(:reason-unknown "(.*)"\)$', r"\1", reason)
            raise Unsupported("z3_unknown", f"z3 gave up ({reason}) within rlimit {CHECK_RLIMIT}")
        return verdict, errors

    def pop(self):
        self.solver.send("(pop 1)")

    def simple(self, facts, goal):
        verdict, errors = self.check(facts + [not_(goal)], SIMPLIFY)
        self.pop()
        return verdict == "unsat"

    def valid(self, facts, goal):
        verdict, errors = self.check(facts + [not_(goal)])
        self.pop()
        if errors:
            raise Unsupported("cutpoint", f"z3: {errors}")
        return verdict == "unsat"

    def values(self, facts, terms):
        verdict, errors = self.check(facts)
        if verdict != "sat":
            self.pop()
            return None
        names = []
        for term in terms:
            self.names += 1
            name = f"cut_probe{self.names}"
            self.solver.send(f"(define-fun {name} () {term[1]} {term[0]})")
            names.append(name)
        found = self.solver.values(names) if names else {}
        self.pop()
        return [found.get(name) for name in names]

    def houdini(self, facts, candidates):
        alive = dict(candidates)
        for _ in range(HOUDINI_ROUNDS):
            if not alive:
                return alive
            goal = and_(*alive.values())
            verdict, errors = self.check(facts + [not_(goal)])
            if verdict == "unsat":
                self.pop()
                return alive
            keys = list(alive)
            names = []
            for key in keys:
                self.names += 1
                name = f"cut_probe{self.names}"
                self.solver.send(f"(define-fun {name} () Bool {alive[key]})")
                names.append(name)
            found = self.solver.values(names)
            self.pop()
            dropped = [key for key, name in zip(keys, names) if found.get(name) != "true"]
            if not dropped:
                raise Unsupported("cutpoint", "z3 gave a model that refutes no candidate")
            for key in dropped:
                del alive[key]
        raise Unsupported("cutpoint", "invariant pruning did not converge")


class CutProof:
    def __init__(self, solver, case, stage, name):
        self.case = case
        self.stage = stage
        self.ctx = case.ctx
        self.loop = PreLoop(case)
        self.setup = stage.setup(case, name)
        program = self.setup.program
        self.program = program
        loops = program.loops()
        self.cuts = sorted(loops)
        if not self.cuts:
            raise Unsupported("cutpoint", "the backend output has no loop")
        self.bodies = loops
        self.checker = Checker(solver, case)
        self.slices = self.slice_words()
        self.scalars = self.scalar_args()
        self.aligns = self.steps()
        self.live = self.liveness()
        self.registers = {cut: self.mentioned(cut) for cut in self.cuts}
        self.fixed_regs = {cut: self.invariant(cut) for cut in self.cuts}
        self.vectors = self.vector_defs()

    def slice_words(self):
        case = self.case
        out = []
        for value, ty in zip(case.args, case.param_types):
            words = case.place.words(self.ctx, value, ty)
            if ty[0] == "slice":
                out.append(SimpleNamespace(base=words[0], length=words[1], size=element_size(ty[1])))
        return out

    def steps(self):
        found = set()
        for cut in self.cuts:
            for key in self.bodies[cut]:
                for inst in self.program.blocks[key].insts:
                    if inst.op in ("AddImm", "SubImm"):
                        step = abs(int(inst.fields.get("imm", 0)))
                        if step > 1 and step & (step - 1) == 0:
                            found.add(step)
        return sorted(found)

    def scalar_args(self):
        case = self.case
        return [(value, ty[1]) for value, ty in zip(case.args, case.param_types) if ty[0] == "int"]

    def reachable(self, cut):
        seen = {cut}
        work = [cut]
        while work:
            key = work.pop()
            for nxt in self.program.succs.get(key, []):
                if nxt in seen or nxt in self.cuts:
                    continue
                seen.add(nxt)
                work.append(nxt)
        return seen

    def liveness(self):
        program = self.program
        uses = {}
        defs = {}
        for key, block in program.blocks.items():
            used, written = set(), set()
            for inst in block.insts:
                reads, writes = operands(inst)
                used |= reads - written
                written |= writes
            for text in block.tfields.values():
                used.update(n for n in REGISTER.findall(str(text)) if n not in written)
            uses[key], defs[key] = used, written
        live = {key: set() for key in program.blocks}
        changed = True
        while changed:
            changed = False
            for key in program.blocks:
                out = set()
                for nxt in program.succs.get(key, []):
                    out |= live.get(nxt, set())
                new = uses[key] | (out - defs[key])
                if new != live[key]:
                    live[key] = new
                    changed = True
        self.written = defs
        return live

    def mentioned(self, cut):
        return sorted((n for n in self.live[cut] if n[0] == "r"), key=lambda n: int(n[1:]))

    def invariant(self, cut):
        written = set()
        for key in self.bodies[cut]:
            written |= self.written[key]
        return [r for r in self.registers[cut] if r not in written]

    def vector_defs(self):
        names = set()
        total = 128
        for key, block in self.program.blocks.items():
            for inst in block.insts:
                f = inst.fields
                vec = int(f.get("vec", 0))
                if inst.op in ARM_VECTOR:
                    if vec % 256 in ((vec // 256) % 256, vec // 65536):
                        names.add(f"f{vec % 256}")
                elif inst.op.startswith("Packed") and f.get("rd") in (f.get("rn"), f.get("rm")):
                    names.add(f["rd"])
                    if vec >= 16:
                        total = max(total, 8 * vec)
        self.vector_bits = max([128] + [8 * int(inst.fields.get("vec", 0)) for block in self.program.blocks.values()
                                        for inst in block.insts if inst.op.startswith("Packed")
                                        and int(inst.fields.get("vec", 0)) >= 16])
        self.steady_vectors = {cut: sorted(n for n in self.live[cut] if n[0] == "f" and n not in names)
                               for cut in self.cuts}
        return {cut: (sorted(n for n in names if n in self.live[cut]), total) for cut in self.cuts}

    def candidates(self, cut, pre, state):
        loop = self.loop
        ctx = self.ctx
        iv = pre.env[loop.iv]
        out = {}
        regs = self.registers[cut]
        steady = self.fixed_regs[cut]
        for index, sl in enumerate(self.slices):
            out[("ivlen", index)] = self.within(iv, sl)
        for r in regs:
            value = state.regs.get(r)
            if value is None:
                continue
            for index, (arg, width) in enumerate(self.scalars):
                out[("arg", r, index)] = op2("=", extract(width - 1, 0, value, 64), arg, width)
            out[("iv", r)] = op2("=", value, iv, 64)
            out[("ge", r)] = f"(bvsge {value} {iv})"
            for k in self.aligns:
                out[("ivmod", r, k)] = op2("=", op2("bvand", op2("bvsub", value, iv, 64), bits(k - 1, 64), 64),
                                           bits(0, 64), 64)
            for index, sl in enumerate(self.slices):
                at = self.pointer(sl, iv)
                end = op2("bvadd", sl.base, op2("bvmul", sl.length, bits(sl.size, 64), 64), 64)
                if r in steady:
                    for k in LEN_OFFSETS:
                        out[("lenoff", r, index, k)] = op2("=", value, op2("bvsub", sl.length, bits(k, 64), 64), 64)
                out[("base", r, index)] = op2("=", value, sl.base, 64)
                out[("len", r, index)] = op2("=", value, sl.length, 64)
                out[("ptr", r, index)] = op2("=", value, at, 64)
                out[("ptrge", r, index)] = f"(bvuge {value} {at})"
                out[("ptrgt", r, index)] = f"(bvugt {value} {at})"
                out[("ptrle", r, index)] = f"(bvule {value} {end})"
                out[("lenle", r, index)] = f"(bvsle {value} {sl.length})"
                for k in self.aligns:
                    out[("ptrmod", r, index, k)] = op2("=", op2("bvand", op2("bvsub", value, at, 64),
                                                                bits(k - 1, 64), 64), bits(0, 64), 64)
            out[("gt", r)] = f"(bvsgt {value} {iv})"
            for b in steady:
                if b != r and b in state.regs:
                    out[("le", r, b)] = f"(bvule {value} {state.regs[b]})"
            for b in steady:
                for c in steady:
                    if r not in steady or len({r, b, c}) < 3 or b > c or b not in state.regs or c not in state.regs:
                        continue
                    total = op2("bvadd", state.regs[b], state.regs[c], 64)
                    out[("sum", r, b, c, None)] = op2("=", value, total, 64)
                    for index, sl in enumerate(self.slices):
                        out[("sum", r, b, c, index)] = op2("=", value, self.pointer(sl, total), 64)
                        out[("sumlen", b, c, index)] = self.within(total, sl)
            for acc in loop.accumulators:
                width = loop.types[acc][1]
                out[("acc", r, acc)] = op2("=", extract(width - 1, 0, value, 64), pre.env[acc], width)
                if width < 64:
                    out[("accz", r, acc)] = op2("=", value, zext(pre.env[acc], width, 64), 64)
                    out[("accs", r, acc)] = op2("=", value, sext(pre.env[acc], width, 64), 64)
        for name in self.steady_vectors[cut]:
            value = state.regs.get(name)
            if value is None:
                continue
            for index, (arg, width) in enumerate(self.scalars):
                lanes = self.vector_bits // width
                out[("splat", name, index)] = op2("=", extract(self.vector_bits - 1, 0, value, 512),
                                                   E.concat(*[arg] * lanes), self.vector_bits)
        names, total = self.vectors[cut]
        if names:
            words = [extract(total - 1, 0, state.regs[n], 512) for n in names if n in state.regs]
            if len(words) == len(names):
                joined = E.concat(*words)
                for acc, fold in loop.folds.items():
                    width = loop.types[acc][1]
                    folded = ctx.bind(L.reduce(fold, joined, total * len(words), width), f"(_ BitVec {width})")
                    name = {"add": "bvadd", "xor": "bvxor", "or": "bvor", "and": "bvand"}[fold]
                    out[("fold", None, acc, fold)] = op2("=", pre.env[acc], folded, width)
                    for r in regs:
                        value = state.regs.get(r)
                        if value is None:
                            continue
                        combined = op2(name, extract(width - 1, 0, value, 64), folded, width)
                        out[("fold", r, acc, fold)] = op2("=", pre.env[acc], combined, width)
        return out

    def within(self, value, sl):
        return and_(f"(bvsge {value} {bits(0, 64)})", f"(bvsle {value} {sl.length})")

    def pointer(self, sl, iv):
        shift = sl.size.bit_length() - 1
        return op2("bvadd", sl.base, op2("bvshl", iv, bits(shift, 64), 64), 64)

    def post_run(self, state, start):
        machine = E.Machine(self.ctx, self.setup.lifter, SEGMENT_BOUND)
        outcome = machine.run(self.program, state, "true", start=start, stops=set(self.cuts))
        return SimpleNamespace(arrivals=machine.arrivals, outcome=outcome, bad=or_(*machine.bad))

    def same_end(self, pre_value, pre_memory, final):
        case = self.case
        saved = case.pre
        case.pre = SimpleNamespace(value=pre_value, memory=pre_memory)
        from .runner import compare_return, compare_memory
        try:
            same_ret, _ = compare_return(case, self.ctx, final, self.stage.returned_words(self.setup, final),
                                         self.setup.sret_base)
            same_memory = compare_memory(case, self.ctx, final, "true")
        finally:
            case.pre = saved
        return and_(same_ret, same_memory)

    def same_memory(self, pre_memory, state):
        case = self.case
        saved = case.pre
        case.pre = SimpleNamespace(value=None, memory=pre_memory)
        from .runner import compare_memory
        try:
            return compare_memory(case, self.ctx, state, "true")
        finally:
            case.pre = saved

    def delta(self, facts, again, start_state, arrival_state, relation):
        probes = []
        keys = []
        for key in relation:
            if key[0] == "iv":
                before = start_state.regs[key[1]]
                after = arrival_state.regs.get(key[1])
                probes.append((op2("bvsub", after, before, 64), "(_ BitVec 64)"))
                keys.append(1)
            elif key[0] == "ptr":
                before = start_state.regs[key[1]]
                after = arrival_state.regs.get(key[1])
                probes.append((op2("bvsub", after, before, 64), "(_ BitVec 64)"))
                keys.append(self.slices[key[2]].size)
        if not probes:
            raise Unsupported("cutpoint", "no induction register relates the loops")
        found = self.checker.values(facts, probes)
        if found is None:
            return None
        seen = {}
        for value, scale, (term, _) in zip(found, keys, probes):
            if value is None:
                continue
            raw = int(value[2:], 16) if value.startswith("#x") else int(value[2:], 2)
            signed = raw - (1 << 64) if raw >> 63 else raw
            if signed < 0 or signed % scale or signed // scale > MAX_STEPS or (again and not signed):
                continue
            seen.setdefault(signed // scale, []).append(op2("=", term, bits(raw, 64), 64))
        order = sorted(seen, key=lambda count: (count == 0, -len(seen[count])))
        for count in order:
            if self.checker.valid(facts, seen[count][0]):
                return count
        positive = [count for count in order if count]
        return positive[0] if positive else 0

    def value_step(self, base, sources, current):
        kept = {}
        for key, goal in current.items():
            for fact in sources:
                if self.checker.simple(base + [fact], goal):
                    kept[key] = goal
                    break
        return kept

    def start(self, cut, base_env, fixed):
        ctx = self.ctx
        pre = self.loop.fresh(base_env, self.case.memory)
        state = self.stage.cut_state(self.case, self.setup)
        for name in self.vectors[cut][0] + self.steady_vectors[cut]:
            state.regs[name] = ctx.fresh("(_ BitVec 512)", f"{name}_")
            for index, (arg, width) in enumerate(self.scalars):
                if fixed is not None and ("splat", name, index) in fixed:
                    lanes = [arg] * (self.vector_bits // width)
                    if self.vector_bits < 512:
                        lanes = [ctx.fresh(f"(_ BitVec {512 - self.vector_bits})", f"{name}_high")] + lanes
                    state.regs[name] = E.concat(*lanes)
        if fixed is not None:
            if any(key[0] == "ivlen" for key in fixed):
                E.BOUNDED.add(pre.env[self.loop.iv])
            for r in self.registers[cut]:
                if ("iv", r) in fixed:
                    state.regs[r] = pre.env[self.loop.iv]
                    continue
                for index, sl in enumerate(self.slices):
                    if ("ptr", r, index) in fixed:
                        state.regs[r] = self.pointer(sl, pre.env[self.loop.iv])
                    elif ("base", r, index) in fixed:
                        state.regs[r] = sl.base
                    elif ("len", r, index) in fixed:
                        state.regs[r] = sl.length
                    else:
                        continue
                    break
        return pre, state, self.candidates(cut, pre, state)

    def phase(self, families, fixed, entry, post_entry, assumptions, base_env):
        loop = self.loop
        starts = {cut: self.start(cut, base_env, None if fixed is None else fixed[cut]) for cut in self.cuts}
        runs = {cut: self.post_run(starts[cut][1], cut) for cut in self.cuts}
        alive = {cut: {k: v for k, v in starts[cut][2].items() if k[0] in families} for cut in self.cuts}

        def facts_of(cut):
            terms = starts[cut][2]
            known = [terms[k] for k in (fixed[cut] if fixed is not None else ())]
            return assumptions + known + [terms[k] for k in alive[cut]]

        for target, cond, state in post_entry.arrivals:
            mine = self.candidates(target, entry.next, state)
            current = {k: v for k, v in mine.items() if k in alive[target]}
            survivors = self.checker.houdini([entry.arrived, cond], current)
            alive[target] = {k: alive[target][k] for k in survivors}
        deltas = {}
        advanced = {}
        checked = {}
        self.debug_alive = alive
        for _ in range(HOUDINI_ROUNDS):
            changed = False
            for cut in self.cuts:
                pre, state, terms = starts[cut]
                keys = dict.fromkeys([*alive[cut], *(fixed[cut] if fixed is not None else ())])
                for number, (target, cond, after) in enumerate(runs[cut].arrivals):
                    if checked.get((cut, number)) == set(alive[cut]):
                        continue
                    checked[(cut, number)] = set(alive[cut])
                    facts = facts_of(cut) + [cond]
                    if (cut, number) not in deltas:
                        deltas[(cut, number)] = self.delta(facts, target == cut, state, after, keys)
                    count = deltas[(cut, number)]
                    if count is None:
                        continue
                    if (cut, count) not in advanced:
                        advanced[(cut, count)] = loop.advance(pre, count)
                    moved = advanced[(cut, count)]
                    mine = self.candidates(target, moved.pre, after)
                    current = {k: v for k, v in mine.items() if k in alive[target]}
                    if families == VALUE_FAMILIES:
                        base = facts[:len(facts) - len(alive[cut]) - 1] + [cond]
                        survivors = self.value_step(base, [terms[k] for k in alive[cut]], current)
                    else:
                        survivors = self.checker.houdini(facts + [moved.alive], current)
                    if len(survivors) != len(alive[target]):
                        alive[target] = {k: alive[target][k] for k in survivors}
                        changed = True
                        deltas = {k: v for k, v in deltas.items() if k[0] != target}
            if not changed:
                break
        else:
            raise Unsupported("cutpoint", "the invariants did not settle")
        relations = {cut: facts_of(cut) for cut in self.cuts}
        values = {cut: [starts[cut][2][k] for k in alive[cut]] for cut in self.cuts}
        bases = {cut: relations[cut][:len(relations[cut]) - len(values[cut])] for cut in self.cuts}
        return SimpleNamespace(starts=starts, runs=runs, alive=alive, deltas=deltas, relations=relations,
                               values=values, bases=bases)

    def prove(self):
        loop = self.loop
        case = self.case
        entry_block = loop.function.blocks[0].label
        entry_env = {name: value for (name, _), value in zip(case.function.params, case.args)}
        entry = loop.segment(entry_block, entry_env, case.memory, "true", False)
        if entry.next is None:
            raise Unsupported("cutpoint", "the source never reaches its loop")
        phi_names = {i.result[0] for i in loop.phis}
        base_env = {k: v for k, v in entry.next.env.items() if k not in phi_names}
        assumptions = [entry.arrived] if loop.pure_entry else []
        post_entry = self.post_run(self.setup.state, None)
        shape = self.phase(SHAPE_FAMILIES, None, entry, post_entry, assumptions, base_env)
        fixed = {cut: dict.fromkeys(shape.alive[cut]) for cut in self.cuts}
        found = self.phase(VALUE_FAMILIES, fixed, entry, post_entry, assumptions, base_env)
        failures = []
        pre0 = entry.next
        valid = self.checker.valid
        for target, cond, state in post_entry.arrivals:
            if not valid([entry.arrived, cond], self.same_memory(pre0.memory, state)):
                failures.append("entry memory")
        finished0 = loop.finish(pre0)
        for alive_cond, final in self.post_returns(post_entry):
            value, memory = ctx_merge(loop, entry, finished0)
            goal = and_(or_(entry.returned, and_(entry.arrived, finished0.returned)), self.same_end(value, memory, final))
            if not valid([alive_cond], goal):
                failures.append("entry return")
        if not valid([], or_(not_(post_entry.outcome.trap), or_(entry.faults, and_(entry.arrived, finished0.faults)))):
            failures.append("entry trap")
        if not valid([], and_(not_(post_entry.bad), not_(post_entry.outcome.stuck))):
            failures.append("entry breaks the calling convention or does not halt")
        for cut in self.cuts:
            pre, state, terms = found.starts[cut]
            relation = found.relations[cut]
            run = found.runs[cut]
            def holds(extra, goal):
                for fact in found.values[cut] or ["true"]:
                    if self.checker.simple(found.bases[cut] + extra + [fact], goal):
                        return True
                return valid(relation + extra, goal)

            worst = 0
            for number, (target, cond, after) in enumerate(run.arrivals):
                count = found.deltas.get((cut, number))
                if count is None:
                    if valid(relation + [cond], "false"):
                        continue
                    failures.append(f"cut {cut} has no step count")
                    continue
                if target == cut and count == 0:
                    failures.append(f"cut {cut} loops without progress")
                    continue
                worst = max(worst, count)
                moved = loop.advance(pre, count)
                parts = [and_(moved.alive, not_(moved.trap), not_(moved.early)),
                         self.same_memory(moved.pre.memory, after)]
                if not all(holds([cond], part) for part in parts):
                    failures.append(f"cut {cut} -> {target} after {count}")
            for alive_cond, final in self.post_returns(run):
                matched = False
                for count in sorted({0, 1, 2, 3, worst}, key=lambda c: (c != worst, c)):
                    moved = loop.advance(pre, count)
                    finished = loop.finish(moved.pre)
                    parts = [and_(moved.alive, not_(moved.trap), not_(finished.arrived), not_(finished.faults),
                                  finished.returned), self.same_end(finished.value, finished.memory, final)]
                    if all(holds([alive_cond], part) for part in parts):
                        matched = True
                        break
                if not matched:
                    failures.append(f"cut {cut} return")
            moved = loop.advance(pre, max(worst, 1))
            if not valid(relation, or_(not_(run.outcome.trap), moved.trap)):
                failures.append(f"cut {cut} trap")
            if not valid(relation, and_(not_(run.bad), not_(run.outcome.stuck))):
                failures.append(f"cut {cut} breaks the calling convention or does not halt")
        return failures, found.deltas

    def post_returns(self, run):
        outcome = run.outcome
        if outcome.returned == "false" or outcome.state is None:
            return []
        return [(outcome.returned, outcome.state)]


def operands(inst):
    fields = inst.fields
    store = inst.op.startswith(STORES)
    reads, writes = set(), set()
    for field, text in fields.items():
        names = set(REGISTER.findall(str(text)))
        if field == "rd" and not store:
            writes |= names
        else:
            reads |= names
    if inst.op in ARM_VECTOR:
        vec = int(fields.get("vec", 0))
        vd, vn, vm = (f"f{vec % 256}", f"f{(vec // 256) % 256}", f"f{vec // 65536}")
        if inst.op == "VLdp":
            writes |= {vd, vn}
        elif inst.op == "VStr":
            reads |= {vd, vn}
        else:
            writes.add(vd)
            reads |= {vn, vm}
            if inst.op in ("VIns", "VBsl", "VBit"):
                reads.add(vd)
    return reads, writes


def ctx_merge(loop, entry, finished):
    side = loop.side
    ret_type = side.types.resolve(loop.function.ret)
    if entry.value is None:
        return finished.value, finished.memory
    if finished.value is None:
        return entry.value, entry.memory
    value = side.values.merge(entry.returned, entry.value, finished.value, ret_type)
    memory = side.merge_memory(entry.returned, entry.memory, finished.memory)
    return value, memory


def element_size(ty):
    if ty[0] == "int":
        return ty[1] // 8
    raise Unsupported("cutpoint", f"slice of {tv.type_text(ty)}")


def prove_loop(solver, case, stage, name):
    proof = CutProof(solver, case, stage, name)
    failures, deltas = proof.prove()
    steps = sorted(set(v for v in deltas.values() if v))
    return failures, steps
