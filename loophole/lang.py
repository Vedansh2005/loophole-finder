"""The small expression language used in rules: parse, evaluate, put into English.

It borrows Python's grammar through `ast` and rejects everything not listed here,
so nothing in a document or an AI reply is ever executed.
"""
import ast
import math
import re
from fractions import Fraction

FUNCS = {"min", "max", "abs", "floor", "ceil", "round"}
ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.BinOp, ast.Add,
           ast.Sub, ast.Mult, ast.Div, ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In,
           ast.NotIn, ast.Name, ast.Load, ast.Constant, ast.Call, ast.IfExp, ast.Tuple, ast.List)
BOOLS = {"true": True, "false": False}


class ModelError(ValueError):
    pass


class Unsettled(Exception):
    """An expression needs an outcome the rules leave open."""


def parse(text: str) -> ast.expr:
    if len(text) > 2000:
        raise ModelError("expression is too long")
    try:
        node = ast.parse(text.strip().replace("&&", " and ").replace("||", " or "), mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ModelError(f"cannot read the expression `{text}`") from None
    for n in ast.walk(node):
        if not isinstance(n, ALLOWED):
            raise ModelError(f"`{type(n).__name__}` is not allowed in `{text}`")
        if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id in FUNCS and n.args and not n.keywords):
            raise ModelError(f"only {', '.join(sorted(FUNCS))} can be called, in `{text}`")
        if isinstance(n, ast.Constant):
            if not isinstance(n.value, (bool, int, float, str)):
                raise ModelError(f"bad value in `{text}`")
            if not isinstance(n.value, str) and not abs(n.value) <= 1e15:
                raise ModelError(f"number too large in `{text}`")
    return node


def names(node) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} - FUNCS - set(BOOLS)


def number(v) -> Fraction:
    return Fraction(str(v))


def literal(text: str, item):
    """Read a stored literal such as '450000', 'false' or 'SC' for a fact."""
    text = str(text).strip()
    if item.type == "boolean":
        if text.lower() not in BOOLS:
            raise ModelError(f"{item.name}: `{text}` is not true or false")
        return BOOLS[text.lower()]
    if item.type == "choice":
        if text not in item.choices:
            raise ModelError(f"{item.name}: `{text}` is not one of {item.choices}")
        return text
    try:
        return number(text.replace(",", ""))
    except (ValueError, ZeroDivisionError):
        raise ModelError(f"{item.name}: `{text}` is not a number") from None


def floor(x):
    return Fraction(math.floor(x))


def evaluate(n, env):
    """Work out an expression with exact fractions. Independent of the Z3 version on purpose."""
    ev = lambda x: evaluate(x, env)
    if isinstance(n, ast.Constant):
        return n.value if isinstance(n.value, (bool, str)) else number(n.value)
    if isinstance(n, ast.Name):
        if n.id in BOOLS:
            return BOOLS[n.id]
        if env[n.id] is None:
            raise Unsettled(n.id)
        return env[n.id]
    if isinstance(n, ast.BoolOp):
        vals = [ev(v) for v in n.values]
        return all(vals) if isinstance(n.op, ast.And) else any(vals)
    if isinstance(n, ast.UnaryOp):
        return not ev(n.operand) if isinstance(n.op, ast.Not) else -ev(n.operand)
    if isinstance(n, ast.BinOp):
        a, b = ev(n.left), ev(n.right)
        if isinstance(n.op, ast.Add):
            return a + b
        if isinstance(n.op, ast.Sub):
            return a - b
        return a * b if isinstance(n.op, ast.Mult) else a / b
    if isinstance(n, ast.IfExp):
        return ev(n.body) if ev(n.test) else ev(n.orelse)
    if isinstance(n, (ast.Tuple, ast.List)):
        return [ev(e) for e in n.elts]
    if isinstance(n, ast.Call):
        args = [ev(a) for a in n.args]
        return {"min": min, "max": max}[n.func.id](args) if n.func.id in ("min", "max") else {
            "abs": abs, "floor": floor, "ceil": lambda x: -floor(-x), "round": lambda x: floor(x + Fraction(1, 2)),
        }[n.func.id](args[0])
    left = ev(n.left)
    for op, right in zip(n.ops, n.comparators):
        right = ev(right)
        if not {ast.Eq: lambda: left == right, ast.NotEq: lambda: left != right, ast.Lt: lambda: left < right,
                ast.LtE: lambda: left <= right, ast.Gt: lambda: left > right, ast.GtE: lambda: left >= right,
                ast.In: lambda: left in right, ast.NotIn: lambda: left not in right}[type(op)]():
            return False
        left = right
    return True


def atoms(node) -> list:
    """The yes/no questions inside a condition."""
    if isinstance(node, ast.BoolOp):
        return [a for v in node.values for a in atoms(v)]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return atoms(node.operand)
    if isinstance(node, ast.Compare) and len(node.ops) > 1:
        chain = [node.left, *node.comparators]
        return [ast.Compare(chain[i], [op], [chain[i + 1]]) for i, op in enumerate(node.ops)]
    if isinstance(node, (ast.Compare, ast.Name)) and not (isinstance(node, ast.Name) and node.id in BOOLS):
        return [node]
    return []


def conjuncts(node) -> list:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        return [c for v in node.values for c in conjuncts(v)]
    return [node]


WORDS = {ast.Eq: "is", ast.NotEq: "is not", ast.Lt: "is less than", ast.LtE: "is at most", ast.Gt: "is more than",
         ast.GtE: "is at least", ast.In: "is", ast.NotIn: "is not"}
FLIP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt,
        ast.In: ast.NotIn, ast.NotIn: ast.In}


def lower_first(s):
    return s[:1].lower() + s[1:] if s[1:2].islower() or s[1:2] == " " else s


def says(n, item, m) -> str:
    """What a rule sets its outcome to, in words."""
    from .model import show
    if isinstance(n, ast.Constant):
        return show(n.value if isinstance(n.value, (bool, str)) else number(n.value), item)
    return show(BOOLS[n.id], item) if isinstance(n, ast.Name) and n.id in BOOLS else english(n, m)


def english(n, m, positive=True) -> str:
    """Plain-language version of an expression, e.g. 'days since delivery is more than 30'."""
    from .model import show
    item = lambda x: (m.fact(x.id) or m.outcome(x.id)) if isinstance(x, ast.Name) else None

    def term(x, ctx=None):
        if isinstance(x, ast.Constant):
            if isinstance(x.value, str) or ctx is None:
                return show(x.value if isinstance(x.value, (str, bool)) else number(x.value), ctx or m.facts[0].model_copy(update={"unit": ""})) if m.facts else str(x.value)
            return show(x.value if isinstance(x.value, bool) else number(x.value), ctx)
        if isinstance(x, ast.Name):
            it = item(x)
            return lower_first(it.label) if it else x.id
        if isinstance(x, (ast.Tuple, ast.List)):
            return " or ".join(term(e, ctx) for e in x.elts)
        return english(x, m)

    if isinstance(n, ast.BoolOp):
        both = isinstance(n.op, ast.And) == positive
        return (" and " if both else " or ").join(
            f"({english(v, m, positive)})" if isinstance(v, ast.BoolOp) else english(v, m, positive) for v in n.values)
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
        return english(n.operand, m, not positive)
    if isinstance(n, ast.Name):
        if n.id in BOOLS:
            return "always" if BOOLS[n.id] == positive else "never"
        it = item(n)
        if it and it.type == "boolean":
            return f"{lower_first(it.label)}: {'yes' if positive else 'no'}"
        return term(n)
    if isinstance(n, ast.Compare):
        chain, parts = [n.left, *n.comparators], []
        for i, op in enumerate(n.ops):
            a, b, kind = chain[i], chain[i + 1], type(op)
            if isinstance(a, ast.Constant) and not isinstance(b, ast.Constant):
                a, b = b, a
                kind = {ast.Lt: ast.Gt, ast.Gt: ast.Lt, ast.LtE: ast.GtE, ast.GtE: ast.LtE}.get(kind, kind)
            if not positive:
                kind = FLIP[kind]
            parts.append(f"{term(a)} {WORDS[kind]} {term(b, item(a))}")
        return (" and " if positive else " or ").join(parts)
    if isinstance(n, ast.IfExp):
        return f"{term(n.body)} if {english(n.test, m)}, otherwise {term(n.orelse)}"
    if isinstance(n, ast.Call):
        args = [term(a) for a in n.args]
        return {"min": "the lower of ", "max": "the higher of "}.get(n.func.id, f"{n.func.id} of ") + " and ".join(args)
    if isinstance(n, ast.BinOp):
        sym = {ast.Add: "+", ast.Sub: "−", ast.Mult: "×", ast.Div: "÷"}[type(n.op)]
        side = lambda x: f"({term(x)})" if isinstance(x, (ast.BinOp, ast.IfExp)) else term(x)
        return f"{side(n.left)} {sym} {side(n.right)}"
    if isinstance(n, ast.UnaryOp):
        return f"−{term(n.operand)}"
    return term(n)
