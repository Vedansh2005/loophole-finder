"""The loophole search. Each detector asks Z3 one precise question about the rules.

Every example Z3 returns is replayed through `logic.run`, which shares no solver code.
An example that does not reproduce there is dropped and counted, never shown.
"""
import ast
import re
import time
from fractions import Fraction

import z3

from . import lang
from .logic import Plan, World, load, one_at_a_time, raw_value, run
from .model import Clause, Model, show

INCOME = re.compile(r"income|salary|earning|wage|turnover|revenue", re.I)
RANK = {"high": 0, "medium": 1, "low": 2}


class OutOfTime(Exception):
    pass


def mag(x):
    return z3.If(x >= 0, x, -x)


def tidy(names):
    names = list(dict.fromkeys(n for n in names if n))
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


ROLES = set("""applicant authority bank borrower buyer candidate citizen client company contractor customer department driver employee employer
government guest host hostel insurer insured institute landlord lender manager member merchant owner parent party patient policyholder provider
seller store student supplier tenant traveller university user vendor worker""".split())


def the(party):
    """'the Student', but plain 'Corvid'."""
    return f"the {party}" if party.split()[-1].lower() in ROLES else party


def cap(s):
    return s[:1].upper() + s[1:]


def plain(v):
    return (int(v) if v == int(v) else float(v)) if isinstance(v, Fraction) else v


class Engine:
    def __init__(self, plan: Plan, clauses: list[Clause] = (), budget=45, timeout=3000):
        self.plan, self.m = plan, plan.m
        self.labels = {c.id: c for c in clauses}
        self.docs = {c.doc for c in clauses}
        self.timeout, self.deadline = timeout, time.monotonic() + budget
        self.checks = self.unknown = self.dropped = 0
        self.found = []

    # ---- asking Z3 -------------------------------------------------------

    def ask(self, solver, *assumptions, polish=False):
        if time.monotonic() > self.deadline:
            raise OutOfTime
        solver.set("timeout", self.timeout)
        self.checks += 1
        result = solver.check(*assumptions)
        if result == z3.unknown and not polish:  # polishing an example that already exists leaves no question open
            self.unknown += 1
        return result

    def exists(self, *cons):
        s = z3.Solver()
        s.add(*cons)
        return s.model() if self.ask(s) == z3.sat else None

    def ordinary(self, world, *cons, near=None, skip=(), first=()):
        """A case that meets the conditions while staying as close to an ordinary one as possible,
        so the example contains only the oddities that matter.

        Facts are set to their usual value one by one wherever Z3 says that is still possible;
        those that have to move are then moved as little as possible.
        """
        s = z3.Solver()
        s.add(*cons)
        if self.ask(s) != z3.sat:
            return None
        best = s.model()
        for goal in first:
            best = self.shrink(s, goal, best)
        stuck = []
        for f in self.m.facts:
            if f.name in skip:
                continue
            home = raw_value(f, near[f.name] if near else lang.literal(f.typical, f))
            s.push()
            s.add(world.raw[f.name] == home)
            if self.ask(s, polish=True) == z3.sat:
                best = s.model()
            else:
                s.pop()
                if f.type == "number":
                    stuck.append(mag(world.raw[f.name] - home))
        for goal in stuck:
            best = self.shrink(s, goal, best)
        return best

    def shrink(self, s, goal, best):
        """Make a whole-number goal as small as possible by halving, and keep it there."""
        size = lambda m: m.eval(goal, model_completion=True).as_long()
        low, high = 0, size(best)
        while low < high:
            mid = (low + high) // 2
            s.push()
            s.add(goal <= mid)
            if self.ask(s, polish=True) == z3.sat:
                best = s.model()
                high = size(best)
            else:
                low = mid + 1
            s.pop()
        s.add(goal <= high)
        if self.ask(s, polish=True) == z3.sat:  # leave the solver on a model it can build on
            best = s.model()
        return best

    # ---- describing where something happens ------------------------------

    def questions(self, *outcomes, deep=False):
        """The distinct yes/no conditions these outcomes turn on."""
        names = set(outcomes)
        if deep:
            names = names.union(*(self.plan.deps[o] for o in outcomes))
        nodes = {}
        for o in sorted(names):
            for r in self.plan.rules[o]:
                sources = [self.plan.when[q] for q in [r.id, *self.plan.beaten_by[r.id]]]
                sources += [n.test for n in ast.walk(self.plan.value[r.id]) if isinstance(n, ast.IfExp)]
                for src in sources:
                    for a in lang.atoms(src):
                        nodes[ast.dump(a)] = a
        return list(nodes.values())

    def region(self, w, model, bad, atoms, context=True):
        """Shrink one example to the few conditions that cause the problem (a minimal unsat core).
        Returns None when the problem depends on amounts rather than on conditions."""
        s = z3.Solver()
        s.add(w.base, context, z3.Not(bad))
        marks = {}
        for i, node in enumerate(atoms):
            z = w.comp.need(node, "boolean")
            truth = z3.is_true(model.eval(z, model_completion=True))
            p = z3.Bool(f"p!{i}")
            s.add(z3.Implies(p, z if truth else z3.Not(z)))
            marks[p] = (node, truth, z if truth else z3.Not(z))
        if self.ask(s, *marks) != z3.unsat:
            return None
        core = {str(c) for c in s.unsat_core()}
        keep = [p for p in marks if str(p) in core]
        for p in list(keep):
            rest = [q for q in keep if q is not p]
            if self.ask(s, *rest) == z3.unsat:
                keep = rest
        return [marks[p] for p in keep]

    def words(self, lits) -> list[str]:
        """Conditions as short phrases, merging those about the same thing ('Days: 31 to 45 days')."""
        ranges, options, other = {}, {}, []
        for node, truth, *_ in lits:
            used = lang.names(node)
            it = len(used) == 1 and (self.m.fact(min(used)) or self.m.outcome(min(used)))
            if it and it.type == "choice":
                left = options.setdefault(it.name, set(it.choices))
                left &= {c for c in it.choices if lang.evaluate(node, {it.name: c}) == truth}
                continue
            if it and it.type == "number" and isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) \
                    and isinstance(node.comparators[0], ast.Constant) and not isinstance(node.ops[0], (ast.In, ast.NotIn)):
                kind = type(node.ops[0]) if truth else lang.FLIP[type(node.ops[0])]
                c, step = lang.number(node.comparators[0].value), self.m.fact(it.name) and lang.number(it.step)
                if kind is not ast.NotEq:
                    lo, hi = ranges.get(it.name, (None, None))  # each end is (value, whether it is included)
                    if kind in (ast.GtE, ast.Gt, ast.Eq):
                        new = (c, kind is not ast.Gt) if not step else ((c // step + 1) * step if kind is ast.Gt else -(-c // step) * step, True)
                        lo = new if lo is None else max(lo, new, key=lambda e: (e[0], not e[1]))
                    if kind in (ast.LtE, ast.Lt, ast.Eq):
                        new = (c, kind is not ast.Lt) if not step else (-(-c // step) * step - step if kind is ast.Lt else c // step * step, True)
                        hi = new if hi is None else min(hi, new, key=lambda e: (e[0], e[1]))
                    ranges[it.name] = lo, hi
                    continue
            text = lang.english(node, self.m, truth)
            other.append(cap(text))
        parts = []
        for name, (lo, hi) in ranges.items():
            f = self.m.fact(name) or self.m.outcome(name)
            if lo and hi and lo[0] == hi[0]:
                text = f"exactly {show(lo[0], f)}"
            elif lo and hi:
                text = f"{'' if lo[1] else 'above '}{show(lo[0], f).removesuffix(' ' + f.unit)} to {'' if hi[1] else 'below '}{show(hi[0], f)}"
            elif lo:
                text = f"{show(lo[0], f)} or more" if lo[1] else f"above {show(lo[0], f)}"
            else:
                text = f"{show(hi[0], f)} or less" if hi[1] else f"below {show(hi[0], f)}"
            parts.append(f"{f.label}: {text}")
        for name, left in options.items():
            f = self.m.fact(name) or self.m.outcome(name)
            gone = [c for c in f.choices if c not in left]
            few = len(left) <= len(gone) or len(left) == 1
            parts.append(f"{f.label}: {'' if few else 'anything but '}{' or '.join(c for c in f.choices if (c in left) == few)}")
        return parts + other

    # ---- recording findings ----------------------------------------------

    def cl(self, rid):
        """How to refer to a rule's clause."""
        r = self.m.rule(rid)
        c = self.labels.get(r.clause)
        name = c.label if c else r.clause
        return f"{c.doc}, clause {name}" if c and len(self.docs) > 1 else f"clause {name}"

    def near_clauses(self, rids):
        order = list(self.labels)
        used = sorted({self.m.rule(r).clause for r in rids}, key=lambda c: order.index(c) if c in order else -1)
        if len(self.docs) > 1:
            return tidy(self.cl(next(r for r in rids if self.m.rule(r).clause == c)) for c in used), len(used)
        return ("clauses " if len(used) > 1 else "clause ") + tidy(self.labels[c].label if c in self.labels else c for c in used), len(used)

    def other_party(self, p):
        rest = [q for q in self.m.parties if q != p]
        return rest[0] if len(rest) == 1 else ""

    def table(self, o, cases):
        """Relevant facts and results for one or more concrete cases, side by side."""
        rel = set().union(*(self.plan.facts_of(x) for x in o))
        rows = [{"name": f.name, "label": f.label, "values": [show(c[f.name], f) for c in cases],
                 "changed": len({c[f.name] for c in cases}) > 1,
                 "usual": all(c[f.name] == lang.literal(f.typical, f) for c in cases)}
                for f in self.m.facts if f.name in rel]
        results = []
        for name in o:
            item, runs = self.m.outcome(name), [run(self.plan, c)[name] for c in cases]
            results.append({"name": name, "label": item.label, "values": [self.answer(item, r) for r in runs],
                            "rules": [r["rules"] for r in runs]})
        return {"facts": rows, "results": results}

    def answer(self, item, r):
        if r["status"] == "conflict":
            return " or ".join(dict.fromkeys(show(v, item) for v in r["answers"].values()))
        return {"gap": "the document does not say", "unsettled": "depends on an open question"}.get(r["status"]) or show(r["value"], item)

    def add(self, kind, severity, title, detail, outcomes, rules, cases, fix, fact="", headers=None, hurts="", helps="", chart=None, where=(), about=""):
        rules = list(dict.fromkeys(rules))
        key = "|".join([kind, *outcomes, fact, *sorted(rules)])
        while any(f["key"] == key for f in self.found):
            key += "+"
        self.found.append({
            "key": key, "kind": kind, "severity": severity, "title": cap(title), "about": cap(about),
            "detail": cap(detail), "where": list(where), "fix": fix, "hurts": hurts, "helps": helps, "rules": rules,
            "clauses": list(dict.fromkeys(self.m.rule(r).clause for r in rules)), "headers": headers or ["Example"],
            "case": self.table(outcomes, cases) if cases else None,
            "facts": {k: plain(v) for k, v in cases[0].items()} if cases else None, "chart": chart, "proved": True})

    def confirmed(self, ok):
        if not ok:
            self.dropped += 1
        return ok

    def active(self, case, o):
        res = run(self.plan, case)
        return [r for n in [*self.plan.deps[o], o] for r in res[n]["rules"]]

    # ---- detectors -------------------------------------------------------

    def conflicts(self):
        w = World(self.plan)
        for o in self.m.outcomes:
            mine = [r.id for r in self.plan.rules[o.name]]
            atoms = self.questions(o.name)
            ctx = w.settled(o.name, inputs_only=True)
            for (a, b), clash in w.pairs.items():
                if a not in mine:
                    continue
                hit = self.ordinary(w, w.base, ctx, clash)
                if hit is None:
                    continue
                case = w.read(hit)
                res = run(self.plan, case)[o.name]
                if not self.confirmed(res["status"] == "conflict" and {a, b} <= set(res["answers"])):
                    continue
                lits = self.region(w, hit, clash, atoms, ctx)
                va, vb = show(res["answers"][a], o), show(res["answers"][b], o)
                cross = self.labels.get(self.m.rule(a).clause) and self.labels.get(self.m.rule(b).clause) \
                    and self.labels[self.m.rule(a).clause].doc != self.labels[self.m.rule(b).clause].doc
                same = self.m.rule(a).clause == self.m.rule(b).clause
                title = f"It says {quoted(va, o)}. It also says {quoted(vb, o)}."
                lead = f"{self.cl(a)} contradicts itself" if same else f"{self.cl(a)} says {va}; {self.cl(b)} says {vb}"
                self.add("conflict", "high", title, f"{lead[0].upper() + lead[1:]}. Both apply at the same time, and "
                         f"{'neither document' if cross else 'nothing'} says which one wins.",
                         [o.name], [a, b], [case], f"Say which one wins, for example “{self.cl(b)} applies despite {self.cl(a)}”, or make the two agree.",
                         where=self.words(lits) if lits else (), about=o.label)

    def gaps(self):
        w = World(self.plan)
        for o in self.m.outcomes:
            if o.combine == "sum" or o.name in self.plan.default:
                continue
            atoms = self.questions(o.name)
            ctx = w.settled(o.name, inputs_only=True)
            bad, blocked = z3.Not(w.decided[o.name]), []
            for _ in range(5):
                hit = self.ordinary(w, w.base, ctx, bad, *blocked)
                if hit is None:
                    break
                case = w.read(hit)
                if not self.confirmed(run(self.plan, case)[o.name]["status"] == "gap"):
                    break
                lits = self.region(w, hit, bad, atoms, ctx)
                if not lits:
                    break
                blocked.append(z3.Not(z3.And(*[z for *_, z in lits])))
                about = {n for node, *_ in lits for n in lang.names(node)}
                near = [r.id for r in self.plan.rules[o.name] if about & lang.names(self.plan.when[r.id])] or [r.id for r in self.plan.rules[o.name]]
                where = self.words(lits)
                self.add("gap", "high" if case_is_common(self, case, o.name) else "medium", f"It never says what happens {place(where)}",
                         f"{self.near_clauses(near)[0]} {'come' if self.near_clauses(near)[1] > 1 else 'comes'} close, but no clause decides this case. Each side can claim whatever suits it.",
                         [o.name], near, [case], "Add a line for this case, or a catch-all such as “in all other cases …”.", where=where, about=o.label)

    def dead(self):
        w = World(self.plan)
        gone = set()
        for r in self.m.rules:
            o, node = self.m.outcome(r.outcome), self.plan.when[r.id]
            s = z3.Solver()
            tracked = {}
            for i, (z, why) in enumerate([*w.domain, *((w.comp.need(c, "boolean"), "+" + lang.english(c, self.m)) for c in lang.conjuncts(node))]):
                p = z3.Bool(f"t!{i}")
                s.assert_and_track(z, p)
                tracked[str(p)] = why
            s.add(w.settled(r.outcome, inputs_only=True))
            state = self.ask(s)
            by = []
            if state == z3.sat:
                s.add(w.active[r.id])
                if self.ask(s) != z3.unsat:
                    continue
                by = self.plan.beaten_by[r.id]
            elif state != z3.unsat:
                continue
            gone.add(r.id)
            good = o.better != "neither" and ast.unparse(self.plan.value[r.id]).lower() not in (
                ("false", "0") if o.better == "higher" else ("true",)) and o.type != "choice" and (o.better == "higher" or o.type == "boolean")
            if by:
                detail = f"Every time {self.cl(r.id)} applies, {tidy(self.cl(q) for q in by)} overrides it."
            else:
                why = [tracked[str(c)] for c in s.unsat_core() if tracked[str(c)]]
                needs, limits = [x[1:] for x in why if x[0] == "+"], [x for x in why if x[0] != "+"]
                detail = "No possible case meets its conditions." if not needs else f"It needs {' and '.join(needs)}" + (
                    f", but {'; '.join(lang.lower_first(x) for x in limits)}." if limits else ". Those can never be true together.")
            self.add("empty_promise" if good else "dead", "high" if good else "low",
                     f"“{r.title}” can never {'be claimed' if good else 'apply'}", detail, [r.outcome], [r.id, *by], [],
                     "Change the conditions so that at least one real case can meet them, or delete the clause.",
                     hurts=o.party if good else "", about=o.label)
        return gone

    def pairwise(self, v, o):
        """Two worlds that differ only in fact v."""
        a = World(self.plan)
        b = World(self.plan, share={k: z for k, z in a.raw.items() if k != v})
        return a, b, z3.And(a.base, b.base, a.settled(o), b.settled(o))

    def ends(self):
        """Final outcomes someone cares about, skipping steps along the way."""
        return [self.m.outcome(n) for n in self.plan.terminal if self.m.outcome(n).better != "neither"]

    def backwards(self):
        done = set()
        for e in self.m.expectations:
            f, o = self.m.fact(e.fact), self.m.outcome(e.outcome)
            a, b, base = self.pairwise(f.name, o.name)
            la, lb = (a.score(o.name), b.score(o.name)) if o.better != "lower" else (-a.score(o.name), -b.score(o.name))
            hit = self.ordinary(a, base, b.raw[f.name] > a.raw[f.name], lb < la if e.direction == "up" else lb > la,
                                skip=(f.name,), first=[b.raw[f.name] - a.raw[f.name]])
            if hit is None:
                continue
            ca, cb = a.read(hit), b.read(hit)
            ra, rb = run(self.plan, ca)[o.name], run(self.plan, cb)[o.name]
            if not self.confirmed(ra["value"] != rb["value"] and ra["status"] == rb["status"] == "ok"):
                continue
            done.add((f.name, o.name))
            self.add("backwards", "high", f"At {show(cb[f.name], f)}, {lang.lower_first(o.label)} {'drops' if e.direction == 'up' else 'jumps'} from {show(ra['value'], o)} to {show(rb['value'], o)}",
                     f"{e.why.rstrip('.')}. Here it goes the other way between {show(ca[f.name], f)} and {show(cb[f.name], f)}.",
                     [o.name], self.active(ca, o.name) + self.active(cb, o.name), [ca, cb],
                     f"Set the rates so that “{lang.lower_first(o.label)}” never {'falls' if e.direction == 'up' else 'rises'} as {lang.lower_first(f.label)} goes up.",
                     fact=f.name, headers=["Lower", "Higher"], hurts=o.party, chart=self.chart(f, o, ca, cb), about=f.label)
        return done

    def cliffs(self, done):
        for o in self.ends():
            if o.type != "number":
                continue
            atoms = self.questions(o.name, deep=True)
            for f in self.m.facts:
                if f.type != "number" or f.name not in self.plan.facts_of(o.name) or (f.name, o.name) in done:
                    continue
                a, b, base = self.pairwise(f.name, o.name)
                x, y = a.out[o.name], b.out[o.name]
                jump = mag(x - y)
                flips = [a.comp.need(n, "boolean") != b.comp.need(n, "boolean") for n in atoms if f.name in self.reach(n)]
                if not flips:
                    continue
                same_unit = f.unit in ("₹", "$", "€", "£", "¥") and f.unit == o.unit
                cons = [base, b.raw[f.name] == a.raw[f.name] + 1, z3.Or(*flips), jump > 0, jump * 10 >= mag(x), jump * 10 >= mag(y)]
                if same_unit:
                    cons.append(jump > 10 * f.step)
                for _ in range(5):
                    hit = self.ordinary(a, *cons, skip=(f.name,))
                    if hit is None:
                        break
                    pattern = [z3.is_true(hit.eval(z, model_completion=True)) for z in flips]
                    same = z3.And(*[z == t for z, t in zip(flips, pattern)])
                    ca, cb = a.read(hit), b.read(hit)
                    ra, rb = run(self.plan, ca)[o.name], run(self.plan, cb)[o.name]
                    if not self.confirmed(ra["status"] == rb["status"] == "ok" and ra["value"] != rb["value"]):
                        break
                    self.cliff(f, o, ca, cb, ra["value"], rb["value"], same_unit, self.worst(jump, [*cons, same]))
                    cons.append(z3.Not(same))

    def reach(self, node):
        """Facts a condition depends on, following outcomes back to their facts."""
        out = set()
        for n in lang.names(node):
            out |= {n} if self.m.fact(n) else self.plan.facts_of(n)
        return out

    def worst(self, goal, cons):
        """The largest value a goal can take, or None if it cannot be pinned down quickly."""
        s = z3.Solver()
        s.add(*cons)
        best = top = None
        for _ in range(30):
            s.push()
            if best is not None:
                s.add(goal > best)
            state = self.ask(s, polish=True)
            if state != z3.sat:
                return best if state == z3.unsat else None
            best = Fraction(str(s.model().eval(goal, model_completion=True)))
            s.pop()
            s.push()
            s.add(goal >= z3.RealVal(str((best + top) / 2 if top is not None else best * 2)))
            state = self.ask(s, polish=True)
            if state == z3.sat:
                best = Fraction(str(s.model().eval(goal, model_completion=True)))
            elif state == z3.unsat:
                top = (best + top) / 2 if top is not None else best * 2
            s.pop()
        return None

    def cliff(self, f, o, ca, cb, va, vb, same_unit, worst):
        up = vb > va
        b_better = up == (o.better == "higher")
        good, bad = (cb, ca) if b_better else (ca, cb)
        vg, vbad = (vb, va) if b_better else (va, vb)
        loss, whole = abs(va - vb), max(abs(va), abs(vb))
        total = loss * 2 >= whole
        chooser = f.controlled_by if f.controlled_by and f.controlled_by != o.party else ""
        severity = "high" if total and (same_unit or chooser) else "medium" if total or same_unit else "low"
        step, side = show(lang.number(f.step), f), "under" if b_better else "over"
        detail = "Nothing else about the case is different."
        if worst and worst > loss:
            detail += f" At worst, this step costs {show(worst, o)}."
        if chooser:
            detail += f" {cap(the(chooser))} controls this, so it can pick the side that costs {the(o.party)} more."
        elif f.controlled_by == o.party and not f.self_declared:
            detail += f" {cap(the(o.party))} controls this, so knowing where the line is saves {show(loss, o)}."
        if same_unit and not b_better and o.better == "higher" and INCOME.search(f.name + f.label):
            even = self.break_even(f, o, ca, vg)
            if even:
                detail += f" Anyone from {show(cb[f.name], f)} to {show(even - lang.number(f.step), f)} ends up with less in total than someone at {show(ca[f.name], f)}."
        fix = f"Let {lang.lower_first(o.label)} change in small steps around {show(good[f.name], f)}, not all at once." if total else \
              f"Apply the new rate only to the part beyond {show(good[f.name], f)}, or add a step in between."
        self.add("cliff", severity, f"{step} {side} {show(good[f.name], f)}, and {lang.lower_first(o.label)} {'jumps' if vbad > vg else 'drops'} from {show(vg, o)} to {show(vbad, o)}", detail, [o.name],
                 [r for r in self.active(good, o.name) + self.active(bad, o.name) if f.name in self.reach(self.plan.when[r]) | self.reach(self.plan.value[r])],
                 [good, bad], fix, fact=f.name, headers=["On the line", f"{step} {side}"], hurts=o.party, helps=chooser, chart=self.chart(f, o, ca, cb), about=f.label)

    def break_even(self, f, o, case, value):
        w = World(self.plan)
        x = w.env[f.name][1]
        s = z3.Optimize()
        s.add(w.base, w.settled(o.name), *w.pin(case, skip=(f.name,)), w.raw[f.name] > raw_value(f, case[f.name]),
              x + w.out[o.name] >= z3.RealVal(str(case[f.name] + value)))
        s.minimize(w.raw[f.name])
        return w.read(s.model())[f.name] if self.ask(s) == z3.sat else None

    def chart(self, f, o, ca, cb):
        """The outcome as one fact moves and everything else stays put."""
        if o.type != "number":
            return None
        step, a, b = lang.number(f.step), ca[f.name], cb[f.name]
        lo_lim, hi_lim = lang.number(f.min or 0), lang.number(f.max) if f.max is not None else b * 2 + 20 * step
        width = max(a / 2, 12 * step, (b - a) * 3)
        lo, hi = max(lo_lim, a - width), min(hi_lim, b + width)
        xs = {lo, hi, a, b}
        for node in [*self.plan.when.values(), *self.plan.value.values()]:
            for n in ast.walk(node):
                if isinstance(n, ast.Compare) and f.name in lang.names(n):
                    xs |= {lang.number(c.value) + d * step for c in ast.walk(n) if isinstance(c, ast.Constant) and not isinstance(c.value, (str, bool)) for d in (-1, 0, 1)}
        n = min(80, int((hi - lo) / step)) or 1
        xs |= {lo + round((hi - lo) * i / n / step) * step for i in range(n + 1)}
        pts = []
        for x in sorted(x for x in xs if lo <= x <= hi):
            r = run(self.plan, {**ca, f.name: x})[o.name]
            pts.append({"x": plain(x), "y": plain(r["value"]) if r["status"] == "ok" else None, "xs": show(x, f), "ys": self.answer(o, r)})
        return {"fact": f.label, "outcome": o.label, "xunit": f.unit, "yunit": o.unit, "points": pts, "mark": [plain(a), plain(b)]}

    def splitting(self):
        for f in self.m.facts:
            if not f.splittable or f.type != "number":
                continue
            for o in self.ends():
                if o.party != f.controlled_by or f.name not in self.plan.facts_of(o.name) or o.type == "choice":
                    continue
                whole = World(self.plan)
                share = {k: z for k, z in whole.raw.items() if k != f.name}
                a, b = World(self.plan, share=share), World(self.plan, share=share)
                sw, sa, sb = (w.score(o.name) for w in (whole, a, b))
                gain = (z3.And(sa == sb, sa > sw) if o.type == "boolean"
                        else z3.And(sa + sb - sw > 0, (sa + sb - sw) * 20 >= mag(sw)))
                cons = [whole.base, a.base, b.base, *(w.settled(o.name) for w in (whole, a, b)), gain,
                        a.raw[f.name] > 0, b.raw[f.name] > 0, a.raw[f.name] + b.raw[f.name] == whole.raw[f.name]]
                hit = self.ordinary(whole, *cons, first=[mag(a.raw[f.name] - b.raw[f.name])])
                if hit is None:
                    continue
                cases = [w.read(hit) for w in (whole, a, b)]
                vals = [run(self.plan, c)[o.name] for c in cases]
                if not self.confirmed(all(v["status"] == "ok" for v in vals)):
                    continue
                v = [x["value"] for x in vals]
                end, detail = lang.lower_first(o.label), "No clause stops this."
                if o.type == "boolean":
                    title = f"Split it in two, and “{end}” becomes {show(v[1], o)}"
                else:
                    diff = abs(v[1] + v[2] - v[0])
                    title = f"Split it in two and {'save' if o.better == 'lower' else 'gain'} {show(diff, o)}"
                    top = self.worst(sa + sb - sw, cons)
                    if top and top > diff:
                        detail += f" At most, one split is worth {show(top, o)}."
                self.add("splitting", "high", title, detail, [o.name], [r for c in cases for r in self.active(c, o.name)],
                         cases, "Add up related amounts within a set period and treat them as one.", fact=f.name, about=f.label,
                         headers=["In one go", "First part", "Second part"], helps=f.controlled_by, hurts=self.other_party(f.controlled_by))

    def honour_system(self):
        for f in self.m.facts:
            if not f.self_declared or not f.controlled_by:
                continue
            for o in sorted(self.ends(), key=lambda o: o.type != "number"):
                if o.party != f.controlled_by or f.name not in self.plan.facts_of(o.name):
                    continue
                a, b, base = self.pairwise(f.name, o.name)
                sa, sb = a.score(o.name), b.score(o.name)
                hit = self.ordinary(a, base, sb > sa)
                if hit is None:
                    continue
                ca, cb = a.read(hit), b.read(hit)
                va, vb = (run(self.plan, c)[o.name] for c in (ca, cb))
                if not self.confirmed(va["status"] == vb["status"] == "ok"):
                    continue
                self.add("honour", "medium", f"Nobody checks “{lang.lower_first(f.label)}”",
                         f"A different answer changes {lang.lower_first(o.label)}, and the document never asks for proof.",
                         [o.name], [r for r in self.active(ca, o.name) + self.active(cb, o.name) if f.name in self.reach(self.plan.when[r]) | self.reach(self.plan.value[r])],
                         [ca, cb], f"Say what evidence is needed for “{lang.lower_first(f.label)}” and who decides.", fact=f.name,
                         headers=["One answer", "Another answer"], about=o.label, helps=f.controlled_by, hurts=self.other_party(f.controlled_by))
                break

    def lockouts(self):
        """Is there a choice for one side that ruins the outcome whatever the other side does?

        Z3 alone often cannot settle "exists a choice such that for all replies", so this plays it out:
        propose a choice, look for a reply that survives it, rule out every choice that reply beats, repeat.
        """
        done = set()
        for o in self.ends():
            facts = self.plan.facts_of(o.name)
            mine = [f for f in self.m.facts if f.name in facts and f.controlled_by == o.party]
            if o.type == "choice" or not o.party or (o.type == "number" and o.better == "lower"):
                continue
            low = z3.RealVal(-1 if o.better == "lower" else 0)
            for f in self.m.facts:
                if f.name in facts and f.controlled_by not in ("", o.party) and self.lockout(f, o, mine, low):
                    done.add((f.name, o.name))
        return done

    def lockout(self, f, o, mine, low):
        def survives(w):
            return z3.And(w.base, w.settled(o.name), w.score(o.name) > low)

        free = {f.name, *(x.name for x in mine)}
        bad = World(self.plan)
        fair = World(self.plan, share={k: z for k, z in bad.raw.items() if k not in free})
        reply_share = {k: z for k, z in bad.raw.items() if k not in {x.name for x in mine}}
        setup = [bad.base, bad.settled(o.name), bad.score(o.name) <= low, survives(fair)]
        for _ in range(40):
            hit = self.ordinary(bad, *setup)
            if hit is None:
                return False
            if not mine:
                break
            reply = World(self.plan, share=reply_share)
            fixed = [survives(reply), *reply.pin(bad.read(hit), skip=[x.name for x in mine])]
            if self.exists(*fixed) is None:
                break
            for extreme in ("minimize", "maximize"):  # the earliest and latest reply each beat the most choices
                opt = z3.Optimize()
                opt.add(*fixed)
                for x in mine:
                    if x.type == "number":
                        getattr(opt, extreme)(reply.raw[x.name])
                if self.ask(opt) != z3.sat:
                    continue
                answer = reply.read(opt.model())
                beaten = World(self.plan, share=reply_share)
                setup += [*beaten.pin({x.name: answer[x.name] for x in mine}), z3.Not(survives(beaten))]
        else:
            self.unknown += 1
            return False
        worst, best = bad.read(hit), fair.read(hit)
        vw, vb = run(self.plan, worst)[o.name], run(self.plan, best)[o.name]
        if not self.confirmed(vw["status"] == vb["status"] == "ok" and vw["value"] != vb["value"]):
            return False
        who = f.controlled_by
        self.add("lockout", "high" if mine else "medium", f"{the(who)} alone can change “{lang.lower_first(o.label)}” from {show(vb['value'], o)} to {show(vw['value'], o)}",
                 f"Once “{lang.lower_first(f.label)}” is {show(worst[f.name], f)}, " +
                 (f"nothing {the(o.party)} does can change it back." if mine else f"the result is fixed, and {the(o.party)} has no say in it."),
                 [o.name], self.active(worst, o.name) + self.active(best, o.name), [best, worst],
                 f"Limit what {the(who)} can choose, or give {the(o.party)} more time or options when it happens.", fact=f.name,
                 headers=["When it works", "When it is blocked"], about=f.label, hurts=o.party, helps=who if who in self.m.parties else "")
        return True

    def one_sided(self):
        for o in self.m.outcomes:
            twin = self.m.outcome(o.mirror_of) if o.mirror_of else None
            if not twin or twin.type != o.type:
                continue
            w = World(self.plan)
            hit = self.ordinary(w, w.base, w.settled(o.name, twin.name), w.out[o.name] != w.out[twin.name])
            if hit is None:
                continue
            case = w.read(hit)
            res = run(self.plan, case)
            a, b = res[o.name]["value"], res[twin.name]["value"]
            if not self.confirmed(a != b):
                continue
            rank = (lambda i, v: i.choices.index(v)) if o.type == "choice" else (lambda i, v: v)
            worse = o if (rank(o, a) < rank(twin, b)) == (o.better == "higher") else twin
            self.add("one_sided", "medium", f"Not equal: {show(a, o)} for one side, {show(b, twin)} for the other",
                     f"{o.label}: {show(a, o)}. {twin.label}: {show(b, twin)}. {cap(the(worse.party))} has the worse deal.", [o.name, twin.name],
                     res[o.name]["rules"] + res[twin.name]["rules"], [case], "Give both sides the same terms, or say why they differ.",
                     hurts=worse.party, helps=(twin if worse is o else o).party, about=o.label)

    def redundant(self, gone):
        for r in self.m.rules:
            if r.id in gone or len(self.plan.rules[r.outcome]) < 2:
                continue
            slim = self.m.model_copy(update={"rules": [
                q.model_copy(update={"overrides": [x for x in q.overrides if x != r.id]}) for q in self.m.rules if q.id != r.id]})
            a = World(self.plan)
            b = World(load(slim), share=a.raw)
            o = r.outcome
            s = z3.Solver()
            s.add(a.base, a.settled(o, inputs_only=True), z3.Or(a.decided[o] != b.decided[o], a.clash[o] != b.clash[o], a.out[o] != b.out[o]))
            if self.ask(s) == z3.unsat:
                self.add("redundant", "low", f"“{r.title}” changes nothing",
                         f"Take {self.cl(r.id)} out and every case still gets the same {lang.lower_first(self.m.outcome(o).label)}. It may be a leftover, or it may be missing words that would give it effect.",
                         [o], [r.id], [], "Delete it, or say what it is meant to add.", about=self.m.outcome(o).label)

    def everything(self):
        try:
            self.conflicts()
            self.gaps()
            gone = self.dead()
            self.cliffs(self.backwards() | self.lockouts())
            self.splitting()
            self.honour_system()
            self.one_sided()
            self.redundant(gone)
            finished = True
        except OutOfTime:
            finished = False
        self.found.sort(key=lambda f: RANK[f["severity"]])
        return {"findings": self.found, "stats": {"checks": self.checks, "unknown": self.unknown, "dropped": self.dropped, "finished": finished}}

    # ---- one person's case -----------------------------------------------

    @one_at_a_time
    def moves(self, case, party):
        """For each fact the party controls, the nearest change that improves a final outcome."""
        out = []
        now = run(self.plan, case)
        for o in self.ends():
            if o.party != party or now[o.name]["status"] != "ok":
                continue
            for f in self.m.facts:
                if f.controlled_by != party or f.name not in self.plan.facts_of(o.name):
                    continue
                w = World(self.plan)
                here = World(self.plan)
                crossed = [w.comp.need(n, "boolean") != here.comp.need(n, "boolean") for n in self.questions(o.name, deep=True)]
                s = z3.Optimize()
                s.add(w.base, w.settled(o.name), here.base, *here.pin(case), *w.pin(case, skip=(f.name,)), z3.Or(*crossed),
                      w.score(o.name) > here.score(o.name), (w.score(o.name) - here.score(o.name)) * 10 >= mag(here.score(o.name)))
                if f.type == "number":
                    s.minimize(mag(w.raw[f.name] - here.raw[f.name]))
                else:
                    s.maximize(w.score(o.name))
                try:
                    if self.ask(s) != z3.sat:
                        continue
                except OutOfTime:
                    self.unknown += 1
                    return out
                new = w.read(s.model())
                then = run(self.plan, new)[o.name]
                if self.confirmed(then["status"] == "ok"):
                    out.append({"fact": f.label, "from": show(case[f.name], f), "to": show(new[f.name], f), "outcome": o.label,
                                "before": show(now[o.name]["value"], o), "after": show(then["value"], o), "unchecked": f.self_declared})
        return out


def place(where):
    """Where a gap lies, as the end of a sentence."""
    at = where[0].split(": ", 1)[-1] if len(where) == 1 else ""
    if at in ("", "yes", "no"):
        return "in this case"
    return f"at {at}" if at.startswith("exactly") else f"from {at}" if " to " in at else f"for {at}"


def quoted(value, o):
    return f"“{value}”" if o.type == "choice" else value


def case_is_common(engine, case, o):
    """An open case is more serious when it takes at most one unusual fact to get there."""
    odd = [f for f in engine.m.facts if f.name in engine.plan.facts_of(o) and case[f.name] != lang.literal(f.typical, f)]
    return len(odd) <= 1


@one_at_a_time
def analyse(m: Model, clauses: list[Clause]) -> dict:
    return Engine(load(m), clauses).everything()
