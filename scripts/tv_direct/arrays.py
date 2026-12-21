from .abstract import parse, show


class Unflattenable(Exception):
    pass


def is_array(sort):
    return isinstance(sort, list) and sort and sort[0] == "Array"


def substitute(node, name, value):
    if isinstance(node, str):
        return value if node == name else node
    if node and node[0] == "lambda" and any(binding[0] == name for binding in node[1]):
        return node
    return [substitute(item, name, value) for item in node]


class Flattener:
    def __init__(self):
        self.declared = {}
        self.defined = {}
        self.memo = {}
        self.out = []

    def rewrite(self, node):
        if isinstance(node, str):
            if node in self.declared or node in self.defined:
                raise Unflattenable(node)
            return node
        if node and node[0] == "select":
            return self.select(node[1], self.rewrite(node[2]))
        if node and node[0] in ("store", "lambda"):
            raise Unflattenable(node[0])
        return [self.rewrite(item) for item in node]

    def select(self, array, index):
        if isinstance(array, str):
            if array in self.declared:
                return [self.declared[array], index]
            if array in self.defined:
                key = (array, show(index))
                found = self.memo.get(key)
                if found is None:
                    body, element = self.defined[array]
                    value = self.select(body, index)
                    found = f"{array}_at{len(self.memo)}"
                    self.out.append(f"(define-fun {found} () {show(element)} {show(value)})")
                    self.memo[key] = found
                return found
            raise Unflattenable(array)
        head = array[0]
        if head == "store":
            return ["ite", ["=", index, self.rewrite(array[2])], self.rewrite(array[3]), self.select(array[1], index)]
        if head == "ite":
            return ["ite", self.rewrite(array[1]), self.select(array[2], index), self.select(array[3], index)]
        if head == "lambda" and len(array[1]) == 1:
            return self.rewrite(substitute(array[2], array[1][0][0], index))
        if isinstance(head, list) and head[:2] == ["as", "const"]:
            return self.rewrite(array[1])
        raise Unflattenable(show(array))

    def line(self, text):
        nodes = parse(text)
        if len(nodes) != 1:
            raise Unflattenable(text)
        node = nodes[0]
        if node[0] == "declare-const" and is_array(node[2]):
            function = f"{node[1]}_fn"
            self.declared[node[1]] = function
            self.out.append(f"(declare-fun {function} ({show(node[2][1])}) {show(node[2][2])})")
            return
        if node[0] == "define-fun" and is_array(node[3]):
            self.defined[node[1]] = (node[4], node[3][2])
            return
        if node[0] == "define-fun":
            rewritten = node[:4] + [self.rewrite(node[4])]
        else:
            rewritten = [node[0]] + [self.rewrite(item) for item in node[1:]]
        self.out.append(show(rewritten))


def flatten(lines, check):
    if not any("Array" in line for line in lines):
        return None
    flattener = Flattener()
    try:
        for text in lines:
            flattener.line(text)
        parsed = parse(check)
        rewritten = show(flattener.rewrite(parsed[0]))
    except (Unflattenable, IndexError):
        return None
    return flattener.out, rewritten
