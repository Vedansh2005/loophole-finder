"""Turns a rule model into Z3 formulas, and also runs it directly on one concrete case."""
import ast
import functools
import keyword
import math
import threading
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter

import z3

from . import lang
from .lang import ModelError
from .model import Model

MAX_LEAVES = 300
Z3_LOCK = threading.RLock()


def one_at_a_time(fn):
    """Z3's shared context is not thread-safe, so everything that uses it takes turns."""
    @functools.wraps(fn)
    def turn(*a, **k):
        with Z3_LOCK:
            return fn(*a, **k)
    return turn


def is_const(e):
    return z3.is_rational_value(z3.simplify(e))


def map_leaves(e, fn, budget=None):
    """Push an operation into the branches of an if-then-else.

    Rules are mostly 'if this, then that number', so doing this before multiplying
    keeps the formulas linear, where Z3 is complete and fast.
    """
    budget = budget if budget is not None else [MAX_LEAVES]
    if z3.is_app_of(e, z3.Z3_OP_ITE) and budget[0] > 0:
        budget[0] -= 1
        c, a, b = e.children()
        return z3.If(c, map_leaves(a, fn, budget), map_leaves(b, fn, budget))
    return fn(e)


def z3_floor(x):
    return z3.ToReal(z3.ToInt(x))


class Compiler:
    """Expression to Z3. Values travel as (kind, z3 expression, choices)."""

    def __init__(self, env):
        self.env, self.side = env, []

    def __call__(self, n, want=None):
        kind, z, choices = self.comp(n, want)
        if kind == "text":
            raise ModelError(f"`{z}` is not a known option here")
        return kind, z, choices

    def need(self, n, kind):
        k, z, _ = self(n)
        if k != kind:
            raise ModelError(f"`{ast.unparse(n)}` should be a {kind}, but it is a {k}")
        return z

    def comp(self, n, want=None):
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool):
                return "boolean", z3.BoolVal(n.value), ()
            if isinstance(n.value, str):
                if want is None:
                    return "text", n.value, ()
                if n.value not in want:
                    raise ModelError(f"`{n.value}` is not one of the options {list(want)}")
                return "choice", z3.IntVal(want.index(n.value)), want
            return "number", z3.RealVal(str(lang.number(n.value))), ()
        if isinstance(n, ast.Name):
            if n.id in lang.BOOLS:
                return "boolean", z3.BoolVal(lang.BOOLS[n.id]), ()
            if n.id not in self.env:
                raise ModelError(f"`{n.id}` is not a known fact or outcome")
            return self.env[n.id]
        if isinstance(n, ast.BoolOp):
            parts = [self.need(v, "boolean") for v in n.values]
            return "boolean", (z3.And if isinstance(n.op, ast.And) else z3.Or)(*parts), ()
        if isinstance(n, ast.UnaryOp):
            if isinstance(n.op, ast.Not):
                return "boolean", z3.Not(self.need(n.operand, "boolean")), ()
            return "number", -self.need(n.operand, "number"), ()
        if isinstance(n, ast.BinOp):
            a, b = self.need(n.left, "number"), self.need(n.right, "number")
            if isinstance(n.op, ast.Add):
                return "number", a + b, ()
            if isinstance(n.op, ast.Sub):
                return "number", a - b, ()
            if isinstance(n.op, ast.Mult):
                return "number", map_leaves(a, lambda x: x * b if is_const(x) else map_leaves(b, lambda y: x * y)), ()
            if not is_const(b):
                self.side.append(b != 0)
            elif z3.is_true(z3.simplify(b == 0)):
                raise ModelError("division by zero")
            return "number", map_leaves(b, lambda y: a / y), ()
        if isinstance(n, ast.IfExp):
            t = self.need(n.test, "boolean")
            (ka, a, ca), (kb, b, cb) = self(n.body, want), self(n.orelse, want)
            if (ka, ca) != (kb, cb):
                raise ModelError(f"both sides of `{ast.unparse(n)}` must be the same kind of thing")
            return ka, z3.If(t, a, b), ca
        if isinstance(n, ast.Call):
            args = [self.need(a, "number") for a in n.args]
            f, x = n.func.id, args[0]
            if f in ("min", "max"):
                for y in args[1:]:
                    x = z3.If(x <= y if f == "min" else x >= y, x, y)
                return "number", x, ()
            if len(args) != 1:
                raise ModelError(f"{f} takes one value")
            half = z3.RealVal("1/2")
            return "number", {"abs": lambda: z3.If(x >= 0, x, -x), "floor": lambda: z3_floor(x),
                              "ceil": lambda: -z3_floor(-x), "round": lambda: z3_floor(x + half)}[f](), ()
        if isinstance(n, ast.Compare):
            chain = [n.left, *n.comparators]
            return "boolean", z3.And(*[self.compare(chain[i], op, chain[i + 1]) for i, op in enumerate(n.ops)]), ()
        raise ModelError(f"cannot use `{ast.unparse(n)}` here")

    def compare(self, a, op, b):
        if isinstance(op, (ast.In, ast.NotIn)):
            if not isinstance(b, (ast.Tuple, ast.List)) or not b.elts:
                raise ModelError(f"`in` needs a list of options, in `{ast.unparse(b)}`")
            hit = z3.Or(*[self.compare(a, ast.Eq(), e) for e in b.elts])
            return hit if isinstance(op, ast.In) else z3.Not(hit)
        (ka, za, ca), (kb, zb, cb) = self.comp(a), self.comp(b)
        if ka == "text" and kb == "choice":
            ka, za, ca = self.comp(a, cb)
        elif kb == "text" and ka == "choice":
            kb, zb, cb = self.comp(b, ca)
        if ka != kb or "text" in (ka, kb) or ca != cb:
            raise ModelError(f"cannot compare `{ast.unparse(a)}` with `{ast.unparse(b)}`")
        if isinstance(op, ast.Eq):
            return za == zb
        if isinstance(op, ast.NotEq):
            return za != zb
        if ka != "number":
            raise ModelError(f"`{ast.unparse(a)}` has no order, so it can only be compared with == or !=")
        return {ast.Lt: za < zb, ast.LtE: za <= zb, ast.Gt: za > zb, ast.GtE: za >= zb}[type(op)]


class Plan:
    """A checked model with parsed expressions and a safe order to work outcomes out in."""

    @one_at_a_time
    def __init__(self, m: Model):
        self.m, errors = m, []

        def attempt(where, text):
            try:
                return lang.parse(text)
            except ModelError as e:
                errors.append(f"{where}: {e}")
                return ast.Constant(True)

        items = [*m.facts, *m.outcomes]
        seen = set()
        for it in items:
            if not it.name.isidentifier() or keyword.iskeyword(it.name) or it.name in lang.FUNCS or it.name.lower() in lang.BOOLS:
                errors.append(f"`{it.name}` cannot be used as a name")
            if it.name in seen:
                errors.append(f"`{it.name}` is defined twice")
            seen.add(it.name)
            if it.type == "choice" and len(set(it.choices)) < 2:
                errors.append(f"{it.name} needs at least two different choices")
        ids = [r.id for r in m.rules]
        errors += [f"rule id {i} is used twice" for i in {i for i in ids if ids.count(i) > 1}]
        for f in m.facts:
            if f.step <= 0:
                errors.append(f"{f.name}: step must be above 0")
            elif f.type == "number":
                try:
                    v = lang.literal(f.typical, f)
                    if not (f.min or 0) <= v <= (f.max if f.max is not None else v):
                        errors.append(f"{f.name}: typical value {f.typical} is outside its range")
                except ModelError as e:
                    errors.append(str(e))
            else:
                try:
                    lang.literal(f.typical, f)
                except ModelError as e:
                    errors.append(str(e))
        self.when = {r.id: attempt(f"{r.id} condition", r.when) for r in m.rules}
        self.value = {r.id: attempt(f"{r.id} value", r.value) for r in m.rules}
        self.default = {o.name: attempt(f"{o.name} default", o.default) for o in m.outcomes if o.default.strip()}
        self.assume = [(a, attempt(f"assumption `{a.expr}`", a.expr)) for a in m.assumptions]
        self.rules = {o.name: [r for r in m.rules if r.outcome == o.name] for o in m.outcomes}
        self.beaten_by = {r.id: [q.id for q in m.rules if r.id in q.overrides] for r in m.rules}
        out = {o.name for o in m.outcomes}
        for r in m.rules:
            if r.outcome not in out:
                errors.append(f"{r.id} sets `{r.outcome}`, which is not an outcome")
            errors += [f"{r.id} overrides {x}, which does not exist" for x in r.overrides if x not in ids]
        for o in m.outcomes:
            if o.mirror_of and o.mirror_of not in out:
                errors.append(f"{o.name} mirrors `{o.mirror_of}`, which is not an outcome")
        for e in m.expectations:
            f = m.fact(e.fact)
            if not f or f.type != "number" or e.outcome not in out:
                errors.append(f"expectation about `{e.fact}` and `{e.outcome}` needs a number fact and an outcome")
        for a, node in self.assume:
            if lang.names(node) & out:
                errors.append(f"assumption `{a.expr}` may only use facts")

        self.needs = {}
        for o in m.outcomes:
            rs = {r.id for r in self.rules[o.name]}
            rs |= {q for r in rs for q in self.beaten_by[r]}
            used = set().union(*(lang.names(self.when[r]) for r in rs), *(lang.names(self.value[r.id]) for r in self.rules[o.name]),
                               lang.names(self.default[o.name]) if o.name in self.default else set())
            self.needs[o.name] = used
        try:
            self.order = [n for n in TopologicalSorter({o: self.needs[o] & out for o in self.needs}).static_order()]
        except CycleError as e:
            errors.append("these outcomes depend on each other in a circle: " + " → ".join(e.args[1]))
            self.order = []
        self.deps = {}
        for o in self.order:
            direct = self.needs[o] & out
            self.deps[o] = direct.union(*(self.deps[d] for d in direct))
        self.terminal = [o.name for o in m.outcomes if not any(o.name in self.needs[p] for p in self.needs)]
        if not m.facts or not m.rules or not m.outcomes:
            errors.append("the model needs at least one fact, one outcome and one rule")
        if not errors:
            World(self, errors=errors)
        self.errors = errors

    def facts_of(self, o):
        """Every fact an outcome depends on, directly or through other outcomes."""
        names = self.needs[o].union(*(self.needs[d] for d in self.deps[o]))
        return {n for n in names if self.m.fact(n)}


def load(m: Model) -> Plan:
    p = Plan(m)
    if p.errors:
        raise ModelError("; ".join(p.errors))
    return p


class World:
    """One possible situation: a symbolic value for every fact, and what the rules make of it.

    Two worlds can share facts, which is how 'same person, one rupee more' is asked.
    """
    count = 0

    def __init__(self, plan: Plan, share=None, errors=None):
        World.count += 1
        self.plan, self.raw, self.env = plan, {}, {}
        self.domain = []  # (z3 condition, description)
        self.applies, self.active, self.value = {}, {}, {}
        self.out, self.decided, self.clash, self.pairs = {}, {}, {}, {}
        m = plan.m
        for f in m.facts:
            raw = (share or {}).get(f.name)
            fresh = f"{f.name}!{World.count}"
            if f.type == "boolean":
                raw = raw if raw is not None else z3.Bool(fresh)
                self.env[f.name] = ("boolean", raw, ())
            elif f.type == "choice":
                raw = raw if raw is not None else z3.Int(fresh)
                self.env[f.name] = ("choice", raw, tuple(f.choices))
                self.domain.append((z3.And(raw >= 0, raw < len(f.choices)), ""))
            else:
                raw = raw if raw is not None else z3.Int(fresh)
                step = lang.number(f.step)
                self.env[f.name] = ("number", z3.ToReal(raw) * z3.RealVal(str(step)), ())
                lo = lang.number(f.min or 0)
                hi = lang.number(f.max) if f.max is not None else Fraction(10**12)
                self.domain.append((raw >= math.ceil(lo / step), f"{f.label} is never below its lowest value"))
                self.domain.append((raw <= math.floor(hi / step), f"{f.label} is never above its highest value"))
            self.raw[f.name] = raw
        self.comp = Compiler(self.env)
        errs = errors if errors is not None else []

        def guard(where, fn, fallback):
            try:
                return fn()
            except ModelError as e:
                errs.append(f"{where}: {e}")
                return fallback

        for a, node in plan.assume:
            self.domain.append((guard(f"assumption `{a.expr}`", lambda: self.comp.need(node, "boolean"), z3.BoolVal(True)),
                                f"{a.why}" + (f" (clause {a.clause})" if a.clause else "")))
        for name in plan.order:
            o = m.outcome(name)
            want = tuple(o.choices) if o.type == "choice" else None
            blank = {"number": z3.RealVal(0), "boolean": z3.BoolVal(False), "choice": z3.IntVal(0)}[o.type]

            def val(where, node):
                k, z, c = self.comp(node, want)
                if k != o.type or (want and c != want):
                    raise ModelError(f"`{ast.unparse(node)}` should be a {o.type} for {o.name}")
                return z

            rules = plan.rules[name]
            for r in rules:
                for rid in [r.id, *plan.beaten_by[r.id]]:
                    if rid not in self.applies:
                        self.applies[rid] = guard(f"{rid} condition", lambda: self.comp.need(plan.when[rid], "boolean"), z3.BoolVal(False))
                self.active[r.id] = z3.And(self.applies[r.id], *[z3.Not(self.applies[q]) for q in plan.beaten_by[r.id]])
                self.value[r.id] = guard(f"{r.id} value", lambda: val(r.id, plan.value[r.id]), blank)
            default = guard(f"{name} default", lambda: val(name, plan.default[name]), blank) if name in plan.default else None
            if o.combine == "sum":
                if o.type != "number":
                    errs.append(f"{name}: only numbers can be summed")
                    continue
                out = default if default is not None else blank
                for r in rules:
                    out = out + z3.If(self.active[r.id], self.value[r.id], 0)
                self.decided[name], self.clash[name] = z3.BoolVal(True), z3.BoolVal(False)
            else:
                out = default if default is not None else blank
                for r in reversed(rules):
                    out = z3.If(self.active[r.id], self.value[r.id], out)
                self.decided[name] = z3.BoolVal(True) if default is not None else z3.Or(*[self.active[r.id] for r in rules])
                for i, a in enumerate(rules):
                    for b in rules[i + 1:]:
                        if a.id not in b.overrides and b.id not in a.overrides:
                            self.pairs[a.id, b.id] = z3.And(self.active[a.id], self.active[b.id], self.value[a.id] != self.value[b.id])
                mine = {r.id for r in rules}
                self.clash[name] = z3.Or(*[c for (a, _), c in self.pairs.items() if a in mine])
            self.out[name] = out
            self.env[name] = (o.type, out, want or ())
        self.domain += [(s, "") for s in self.comp.side]

    @property
    def base(self):
        return z3.And(*[d for d, _ in self.domain])

    def settled(self, *outcomes, inputs_only=False):
        """These outcomes, and everything they rest on, have exactly one answer."""
        names = set().union(*(self.plan.deps[o] for o in outcomes))
        if not inputs_only:
            names |= set(outcomes)
        return z3.And(*[z3.And(self.decided[n], z3.Not(self.clash[n])) for n in names])

    def score(self, o):
        """An outcome as a number where higher suits its party better."""
        item, z = self.plan.m.outcome(o), self.out[o]
        z = {"boolean": lambda: z3.If(z, z3.RealVal(1), z3.RealVal(0)), "choice": lambda: z3.ToReal(z), "number": lambda: z}[item.type]()
        return -z if item.better == "lower" else z

    def read(self, model) -> dict:
        """The concrete case Z3 found, as ordinary values."""
        case = {}
        for f in self.plan.m.facts:
            v = model.eval(self.raw[f.name], model_completion=True)
            if f.type == "boolean":
                case[f.name] = z3.is_true(v)
            elif f.type == "choice":
                case[f.name] = f.choices[v.as_long()]
            else:
                case[f.name] = v.as_long() * lang.number(f.step)
        return case

    def pin(self, case, skip=()):
        """Fix facts to a concrete case."""
        out = []
        for f in self.plan.m.facts:
            if f.name in skip or f.name not in case:
                continue
            v = case[f.name]
            out.append(self.raw[f.name] == raw_value(f, v))
        return out


def raw_value(f, v):
    if f.type == "boolean":
        return z3.BoolVal(v)
    if f.type == "choice":
        return z3.IntVal(f.choices.index(v))
    return z3.IntVal(round(Fraction(v) / lang.number(f.step)))


def run(plan: Plan, case: dict) -> dict:
    """Apply the rules to one concrete case without Z3."""
    m, env, applies, result = plan.m, dict(case), {}, {}

    def does(rid):
        if rid not in applies:
            applies[rid] = lang.evaluate(plan.when[rid], env)
        return applies[rid]

    for name in plan.order:
        o = m.outcome(name)
        r = result[name] = {"status": "ok", "value": None, "rules": [], "beaten": [], "answers": {}}
        try:
            for rule in plan.rules[name]:
                if not does(rule.id):
                    continue
                if any(does(q) for q in plan.beaten_by[rule.id]):
                    r["beaten"].append(rule.id)
                    continue
                r["rules"].append(rule.id)
                r["answers"][rule.id] = lang.evaluate(plan.value[rule.id], env)
            values = list(r["answers"].values())
            default = lang.evaluate(plan.default[name], env) if name in plan.default else None
            if o.combine == "sum":
                r["value"] = sum(values, default or Fraction(0))
            elif not values:
                r["value"], r["status"] = default, "ok" if default is not None else "gap"
            elif any(v != values[0] for v in values):
                r["status"] = "conflict"
            else:
                r["value"] = values[0]
        except lang.Unsettled:
            r["status"] = "unsettled"
        except ZeroDivisionError:
            r["status"] = "gap"
        env[name] = r["value"]
    return result


def assumptions_hold(plan: Plan, case: dict) -> bool:
    return all(lang.evaluate(node, case) for _, node in plan.assume)
