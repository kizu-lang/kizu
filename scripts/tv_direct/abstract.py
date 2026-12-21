import re

TOKEN = re.compile(r"\(|\)|[^\s()]+")
SORT = re.compile(r"^\((?:declare-const|define-fun) (\S+) (?:\(\) )?\(_ BitVec (\d+)\)")
LITERAL = re.compile(r"^\(_ bv\d+ (\d+)\)$")
DIVIDE = ("bvsdiv", "bvudiv", "bvsrem", "bvurem")


def parse(text):
    stack = [[]]
    for token in TOKEN.findall(text):
        if token == "(":
            stack.append([])
        elif token == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(token)
    return stack[0]


def show(node):
    if isinstance(node, str):
        return node
    return "(" + " ".join(show(item) for item in node) + ")"


class Abstraction:
    def __init__(self, lines):
        self.widths = {}
        for line in lines:
            match = SORT.match(line)
            if match:
                self.widths[match.group(1)] = int(match.group(2))
        self.functions = {}
        self.products = {}
        self.changed = False

    def width(self, node, scope):
        if isinstance(node, str):
            return scope.get(node, self.widths.get(node))
        head = node[0]
        if head == "_" and len(node) == 3 and node[1].startswith("bv"):
            return int(node[2])
        if isinstance(head, list) and head[0] == "_":
            inner = self.width(node[1], scope)
            if inner is None:
                return None
            if head[1] in ("zero_extend", "sign_extend"):
                return inner + int(head[2])
            if head[1] == "extract":
                return int(head[2]) - int(head[3]) + 1
            if head[1] in ("rotate_left", "rotate_right"):
                return inner
            return None
        if head == "concat":
            total = 0
            for item in node[1:]:
                part = self.width(item, scope)
                if part is None:
                    return None
                total += part
            return total
        if head == "ite":
            return self.width(node[2], scope) or self.width(node[3], scope)
        if head == "select":
            return None
        if isinstance(head, str) and head.startswith("bv") and head not in ("bvult", "bvule", "bvslt", "bvsle",
                                                                            "bvugt", "bvuge", "bvsgt", "bvsge"):
            for item in node[1:]:
                found = self.width(item, scope)
                if found is not None:
                    return found
        return None

    def rewrite(self, node, scope):
        if isinstance(node, str):
            return node
        if node and node[0] == "lambda":
            inner = dict(scope)
            for binder in node[1]:
                if len(binder) == 2 and isinstance(binder[1], list) and binder[1][:2] == ["_", "BitVec"]:
                    inner[binder[0]] = int(binder[1][2])
            return ["lambda", node[1]] + [self.rewrite(item, inner) for item in node[2:]]
        items = [self.rewrite(item, scope) for item in node]
        head = items[0] if items else None
        if head in DIVIDE and len(items) == 3:
            width = self.width(items[1], scope) or self.width(items[2], scope)
            if width is not None:
                return self.call(head, width, items[1:])
        if head == "bvmul" and len(items) == 3 and not any(self.literal(item) for item in items[1:]):
            width = self.width(items[1], scope) or self.width(items[2], scope)
            if width is not None and not scope:
                node = self.call("bvmul", width, items[1:])
                self.products.setdefault(width, []).append(node)
                return node
        return items

    def literal(self, node):
        return isinstance(node, list) and len(node) == 3 and node[0] == "_" and node[1].startswith("bv")

    def call(self, head, width, args):
        name = f"{head}_{width}"
        self.functions[name] = width
        self.changed = True
        return [name] + args

    def declarations(self):
        return [f"(declare-fun {name} ((_ BitVec {w}) (_ BitVec {w})) (_ BitVec {w}))"
                for name, w in sorted(self.functions.items())]

    def symmetry(self):
        out = []
        seen = set()
        for nodes in self.products.values():
            unique = []
            for node in nodes:
                text = show(node)
                if text not in seen:
                    seen.add(text)
                    unique.append(node)
            for index, left in enumerate(unique):
                for right in unique[index:]:
                    a, b = show(left[1]), show(left[2])
                    c, d = show(right[1]), show(right[2])
                    out.append(f"(assert (=> (and (= {a} {d}) (= {b} {c})) (= {show(left)} {show(right)})))")
        return out


def abstract(lines, check):
    model = Abstraction(lines)
    out = []
    for line in lines:
        out.append(" ".join(show(node) for node in (model.rewrite(item, {}) for item in parse(line))))
    check = " ".join(show(model.rewrite(item, {})) for item in parse(check))
    if not model.changed:
        return None
    return model.declarations() + out + model.symmetry(), check
