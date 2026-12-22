"""Checks that the logic says what the document says.

1. Grounding: every rule quotes its clause word for word, and every number in it appears there.
2. Coverage: every clause is either used by a rule or explained away.
3. Test cases: Z3 picks a short list of situations such that any single slip in the
   translation would change at least one answer. A person or a second AI answers them
   from the text alone.
4. Second reading: an independent translation is compared with the first by Z3.
"""
import ast
import copy
import re
from fractions import Fraction

import z3

from . import lang
from .findings import Engine, OutOfTime, plain
from .lang import ModelError
from .logic import Plan, World, load, one_at_a_time, run
from .model import Clause, Model, show
from .text import numbers


def squash(s):
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip(" .;,\"'")


def constants(node):
    return [lang.number(n.value) for n in ast.walk(node) if isinstance(n, ast.Constant) and not isinstance(n.value, (bool, str))]


def grounded(value, present):
    """Is a number in the text, directly or through an everyday conversion (percent, months, years)?"""
    if value in (0, 1, 100):
        return True
    ways = {value, value * 100, 100 - value * 100, 1 - value, 100 - value, value / 30, value / 12, value / 7, value / 365, value / 24, value / 60, value - 1, value + 1}
    return bool(ways & present)


def grounding(m: Model, clauses: list[Clause]) -> dict:
    plan, text = Plan(m), {c.id: c.text for c in clauses}
    rules, notes, seen = {}, {}, {c.id: numbers(c.text) for c in clauses}
    for r in m.rules:
        issues, notes[r.id] = [], []
        source = text.get(r.clause)
        if source is None:
            issues.append(f"Clause {r.clause} is not in the document.")
        else:
            parts = [squash(p) for p in re.split(r"\.\.\.|…", r.quote) if squash(p)]
            if not parts or not all(p in squash(source) for p in parts):
                issues.append("The quoted words are not in that clause.")
            for v in dict.fromkeys(constants(plan.when[r.id]) + constants(plan.value[r.id])):
                if not grounded(v, seen[r.clause]):
                    home = next((c for c in clauses if v in seen[c.id]), None)
                    if home:
                        notes[r.id].append(f"The number {plain(v)} comes from clause {home.label}, not this one.")
                    else:
                        issues.append(f"The number {plain(v)} is in the logic but nowhere in the document.")
        rules[r.id] = issues
    used = {r.clause for r in m.rules} | {a.clause for a in m.assumptions}
    excused = {s.clause: s.why for s in m.skipped}
    coverage = []
    for c in clauses:
        state = "used" if c.id in used else "skipped" if c.id in excused else "missed"
        coverage.append({"clause": c.id, "state": state, "why": excused.get(c.id, "")})
    return {"rules": rules, "notes": notes, "coverage": coverage}


# ---- test cases chosen by mutation ---------------------------------------

def edited(node, path_id, change):
    """A copy of an expression with one numbered node changed."""
    node = copy.deepcopy(node)
    holder = ast.Expression(node)
    target = list(ast.walk(holder))[path_id]
    new = change(target)
    for parent in ast.walk(holder):
        for field, val in ast.iter_fields(parent):
            if val is target:
                setattr(parent, field, new)
            elif isinstance(val, list):
                setattr(parent, field, [new if v is target else v for v in val])
    return ast.unparse(holder.body)


def slips(m: Model, plan: Plan):
    """Plausible single mistakes a translator could make: (what, rule id, outcome, changed model)."""
    def with_rule(r, **change):
        return m.model_copy(update={"rules": [q.model_copy(update=change) if q.id == r.id else q for q in m.rules]})

    for r in m.rules:
        when = plan.when[r.id]
        for i, n in enumerate(ast.walk(ast.Expression(when))):
            if isinstance(n, ast.BoolOp):
                for k in range(len(n.values)):
                    rest = [v for j, v in enumerate(n.values) if j != k]
                    new = rest[0] if len(rest) == 1 else ast.BoolOp(n.op, rest)
                    yield f"left out “{lang.english(n.values[k], m)}”", r, with_rule(r, when=edited(when, i, lambda t, new=new: new))
                flip = ast.Or() if isinstance(n.op, ast.And) else ast.And()
                yield "mixed up “and” with “or”", r, with_rule(r, when=edited(when, i, lambda t: ast.BoolOp(flip, t.values)))
            elif isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in lang.FLIP:
                for a, b in ((n.left, n.comparators[0]), (n.comparators[0], n.left)):
                    f = isinstance(a, ast.Name) and m.fact(a.id)
                    if f and isinstance(b, ast.Constant) and not isinstance(b.value, (str, bool)) and not isinstance(n.ops[0], (ast.Eq, ast.NotEq)):
                        for d in (-1, 1):
                            moved = ast.Constant(float(lang.number(b.value) + d * lang.number(f.step)))
                            swap = lambda t, b=b, moved=moved: ast.Compare(moved if t.left.__class__ is ast.Constant else t.left, t.ops,
                                                                           t.comparators if t.left.__class__ is ast.Constant else [moved])
                            yield f"misread the limit {show(lang.number(b.value), f)}", r, with_rule(r, when=edited(when, i, swap))
        if ast.unparse(when) != "True" and not isinstance(when, ast.BoolOp):
            yield "missed the condition", r, with_rule(r, when="true")
        val = plan.value[r.id]
        for i, n in enumerate(ast.walk(ast.Expression(val))):
            if isinstance(n, ast.Constant) and not isinstance(n.value, str):
                new = ast.Constant(not n.value) if isinstance(n.value, bool) else ast.Constant(float(lang.number(n.value) * 2 + 1))
                yield "got the amount or answer wrong", r, with_rule(r, value=edited(val, i, lambda t, new=new: new))
        for x in r.overrides:
            yield f"missed that it beats {x}", r, with_rule(r, overrides=[y for y in r.overrides if y != x])


def differ(a, b):
    return (a["status"], a["value"]) != (b["status"], b["value"])


@one_at_a_time
def test_cases(m: Model, clauses=()) -> dict:
    """The smallest list we can find of cases that would expose every plausible slip."""
    plan = load(m)
    eng = Engine(plan, clauses, budget=30, timeout=1500)
    pool, kills, unsettled = [], [], 0
    base = World(plan)
    for what, r, mutant in slips(m, plan):
        try:
            other = load(mutant)
        except ModelError:
            continue
        o = r.outcome
        hit = [i for i, (case, name) in enumerate(pool) if name == o and differ(run(plan, case)[o], run(other, case)[o])]
        if not hit:
            w = World(other, share=base.raw)
            both = z3.And(base.settled(o), z3.Or(w.clash[o], z3.Not(w.decided[o]), w.out[o] != base.out[o]))
            before = eng.unknown
            try:
                found = eng.exists(base.base, base.settled(o, inputs_only=True), w.settled(o, inputs_only=True), both) and \
                    eng.ordinary(base, base.base, w.settled(o, inputs_only=True), both)
            except OutOfTime:
                found, eng.unknown = None, eng.unknown + 1
            if not found:
                unsettled += eng.unknown > before  # otherwise no case tells them apart, so the slip would not matter
                continue
            pool.append((base.read(found), o))
            hit = [len(pool) - 1]
        kills.append(set(hit))
    todo, chosen = list(range(len(kills))), []
    while todo:
        best = max(range(len(pool)), key=lambda i: sum(i in kills[k] for k in todo))
        chosen.append(best)
        todo = [k for k in todo if best not in kills[k]]
    out = []
    for i in chosen:
        case, o = pool[i]
        res, item = run(plan, case)[o], m.outcome(o)
        trail = [q for n in [*plan.deps[o], o] for q in run(plan, case)[n]["rules"]]
        t = eng.table([o], [case])
        out.append({"id": f"T{len(out) + 1}", "facts": {k: plain(v) for k, v in case.items()}, "shown": t["facts"], "outcome": o, "label": item.label,
                    "answer": eng.answer(item, res), "rules": trail, "catches": sum(i in k for k in kills)})
    return {"cases": out, "slips": len(kills), "unsettled": unsettled}


# ---- two independent readings --------------------------------------------

@one_at_a_time
def compare(first: Model, second: Model, clauses=()) -> dict:
    """Situations where two translations of the same text give different answers, and the outcomes the solver could not decide."""
    pa, pb = load(first), load(second)
    eng, out, unsettled = Engine(pa, clauses, budget=30), [], []
    a = World(pa)
    b = World(pb, share=a.raw)
    for o in first.outcomes:
        n = o.name
        bad = z3.Or(a.decided[n] != b.decided[n], a.clash[n] != b.clash[n],
                    z3.And(a.decided[n], z3.Not(a.clash[n]), a.out[n] != b.out[n]))
        ctx = z3.And(a.base, b.base, a.settled(n, inputs_only=True), b.settled(n, inputs_only=True))
        nodes = {ast.dump(x): x for x in [*eng.questions(n), *Engine(pb).questions(n)]}
        blocked, before = [], eng.unknown
        for _ in range(3):
            try:
                hit = eng.ordinary(a, ctx, bad, *blocked)
            except OutOfTime:
                hit, eng.unknown = None, eng.unknown + 1
            if hit is None:
                break
            case = a.read(hit)
            ra, rb = run(pa, case)[n], run(pb, case)[n]
            if not eng.confirmed(differ(ra, rb)):
                break
            try:
                lits = eng.region(a, hit, bad, list(nodes.values()), ctx)
            except OutOfTime:
                lits, eng.unknown = [], eng.unknown + 1
            out.append({"facts": {k: plain(v) for k, v in case.items()}, "shown": eng.table([n], [case])["facts"], "outcome": n, "label": o.label,
                        "first": eng.answer(o, ra), "second": eng.answer(o, rb), "where": eng.words(lits) if lits else [],
                        "rules": ra["rules"], "second_rules": rb["rules"]})
            if not lits:
                break
            blocked.append(z3.Not(z3.And(*[z for *_, z in lits])))
        if eng.unknown > before:
            unsettled.append(o.label)
    return {"differences": out, "unsettled": unsettled}


def parse_case(m: Model, facts: dict) -> dict:
    """Read a case from outside, checking every value."""
    case = {}
    for f in m.facts:
        v = facts.get(f.name, f.typical)
        v = lang.literal("true" if v is True else "false" if v is False else str(v), f)
        if f.type == "number":
            step = lang.number(f.step)
            v = Fraction(round(v / step)) * step
        case[f.name] = v
    return case
