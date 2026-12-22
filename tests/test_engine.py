"""Each detector against a tiny rule set where the right answer is known in advance."""
from fractions import Fraction

import pytest

from loophole.findings import Engine
from loophole.lang import ModelError
from loophole.logic import load
from loophole.model import Assumption, Expectation, Fact, Model, Outcome, Rule, show


def F(name, type="number", **k):
    k.setdefault("typical", {"number": "10", "boolean": "false"}.get(type) or k["choices"][0])
    return Fact(name=name, label=name.capitalize(), type=type, **k)


def O(name, type="number", **k):
    return Outcome(name=name, label=name.capitalize(), type=type, **{"party": "You", "better": "higher", **k})


def R(i, when, outcome, value, *over):
    return Rule(id=f"R{i}", clause=str(i), quote="q", title=f"rule {i}", when=when, outcome=outcome, value=str(value), overrides=list(over))


def model(facts, outcomes, rules, **k):
    return Model(title="t", kind="k", parties=["You", "Them"], facts=facts, outcomes=outcomes, rules=rules, **k)


def find(m, kind=None):
    res = Engine(load(m)).everything()
    assert res["stats"]["finished"] and not res["stats"]["dropped"] and not res["stats"]["unknown"]
    return [f for f in res["findings"] if kind in (None, f["kind"])]


def test_income_cliff_and_the_trap_behind_it():
    m = model([F("income", unit="₹", max=5_000_000, typical="450000")], [O("grant", unit="₹")],
              [R(1, "income <= 800000", "grant", 50000), R(2, "income > 800000", "grant", 0)])
    [c] = find(m)
    assert c["kind"] == "cliff" and c["severity"] == "high"
    assert c["title"] == "₹1 over ₹8,00,000, and grant drops from ₹50,000 to ₹0"
    assert "from ₹8,00,001 to ₹8,49,999" in c["detail"]


def test_gap_is_reported_as_the_exact_missing_range():
    m = model([F("day", max=90)], [O("refund", unit="%")], [R(1, "day < 30", "refund", 100), R(2, "day > 30", "refund", 0)])
    [g] = find(m, "gap")
    assert g["where"] == ["Day: exactly 30"] and g["title"] == "It never says what happens at exactly 30"


def test_gap_found_once_per_region():
    m = model([F("day", max=90), F("kind", "choice", choices=["a", "b", "c"])], [O("ok", "boolean")],
              [R(1, "kind == 'a'", "ok", "true"), R(2, "kind == 'b' and day <= 5", "ok", "false")])
    gaps = [g["where"] for g in find(m, "gap")]
    assert len(gaps) == 2 and ["Kind: c"] in gaps


def test_conflict_and_override():
    rules = [R(1, "day <= 30", "refund", 100), R(2, "sale", "refund", 0), R(3, "day > 30", "refund", 0)]
    m = model([F("day", max=90), F("sale", "boolean")], [O("refund")], rules)
    [c] = find(m, "conflict")
    assert set(c["rules"]) == {"R1", "R2"} and c["where"] == ["Day: 30 or less", "Sale: yes"]
    m.rules[1].overrides = ["R1"]
    assert not find(m, "conflict")


def test_promise_that_can_never_be_claimed():
    m = model([F("filed", max=60, controlled_by="You"), F("report", max=60, typical="12")], [O("paid", "boolean", default="false")],
              [R(1, "filed <= 7 and filed >= report", "paid", "true")],
              assumptions=[Assumption(expr="report >= 10", why="Reports come out on day 10 at the earliest", clause="5")])
    [d] = find(m, "empty_promise")
    assert "reports come out on day 10" in d["detail"]


def test_splitting_around_a_limit():
    m = model([F("amount", unit="₹", max=100000, typical="4000", splittable=True, controlled_by="You")],
              [O("approval", "boolean", better="lower")], [R(1, "amount > 10000", "approval", "true"), R(2, "amount <= 10000", "approval", "false")])
    [s] = find(m, "splitting")
    assert s["helps"] == "You" and s["hurts"] == "Them"


def test_no_splitting_gain_when_flat_percentage():
    m = model([F("amount", unit="₹", max=100000, splittable=True, controlled_by="You")], [O("cash", unit="₹")], [R(1, "true", "cash", "amount * 0.1")])
    assert not find(m, "splitting") and not find(m, "cliff")


def test_lockout_needs_every_reply_to_fail():
    facts = [F("report", min=1, max=20, controlled_by="Them", typical="3"), F("claim", max=60, controlled_by="You", typical="5")]
    paid = O("paid", "boolean", default="false")
    [x] = find(model(facts, [paid], [R(1, "claim <= 7 and claim >= report", "paid", "true")]), "lockout")
    assert x["hurts"] == "You" and x["helps"] == "Them" and x["severity"] == "high"
    assert not find(model(facts, [paid], [R(1, "claim <= 40 and claim >= report", "paid", "true")]), "lockout")


def test_backwards_and_one_sided_and_honour():
    m = model([F("years", max=40, typical="3"), F("ill", "boolean", self_declared=True, controlled_by="You")],
              [O("pay", unit="₹"), O("mine", unit="days", better="lower"), O("theirs", unit="days", better="lower", party="Them", mirror_of="mine")],
              [R(1, "years < 5", "pay", 900), R(2, "years >= 5", "pay", "500 + (300 if ill else 0)"), R(3, "true", "mine", 90), R(4, "true", "theirs", 7)],
              expectations=[Expectation(fact="years", outcome="pay", direction="up", why="Longer service should not pay less")])
    kinds = {f["kind"]: f for f in find(m)}
    assert kinds["backwards"]["hurts"] == "You"
    assert kinds["one_sided"]["hurts"] == "You" and kinds["one_sided"]["helps"] == "Them"
    assert "honour" in kinds


def test_exact_point_in_a_worked_out_amount():
    m = model([F("down", max=43200)], [O("up", unit="%"), O("credit", unit="%")],
              [R(1, "true", "up", "100 - down * 100 / 43200"), R(2, "up > 95", "credit", 10), R(3, "up < 95", "credit", 50)])
    [g] = find(m, "gap")
    assert g["where"] == ["Up: exactly 95%"] and g["facts"]["down"] == 2160


def test_redundant_rule():
    m = model([F("day", max=90)], [O("fee")], [R(1, "day <= 30", "fee", 5), R(2, "day > 30", "fee", 9), R(3, "day <= 10", "fee", 5)])
    assert [f["rules"] for f in find(m, "redundant")] == [["R3"]]


def test_clean_rules_give_no_findings():
    m = model([F("day", max=90)], [O("fee", better="lower", unit="₹")], [R(1, "true", "fee", "day * 2")])
    assert find(m) == []


def test_products_of_bands_stay_solvable():
    m = model([F("bill", unit="₹", max=1_000_000, typical="50000"), F("age", max=100, typical="40")],
              [O("share"), O("payout", unit="₹")],
              [R(1, "age <= 60", "share", 1), R(2, "age > 60", "share", "0.8"), R(3, "true", "payout", "min(bill, 500000) * share")])
    assert [f["title"] for f in find(m, "cliff")] == ["1 over 60, and payout drops from ₹50,000 to ₹40,000"]


@pytest.mark.parametrize("when", ["__import__('os')", "days.x > 1", "day ** 2 > 1", "day == 'x'", "nope > 1", "day", "day >"])
def test_bad_expressions_are_refused(when):
    with pytest.raises(ModelError):
        load(model([F("day", max=9, typical="1")], [O("fee")], [R(1, when, "fee", 1)]))


def test_circular_outcomes_are_refused():
    with pytest.raises(ModelError, match="circle"):
        load(model([F("day", max=9, typical="1")], [O("a"), O("b")], [R(1, "b > 1", "a", 1), R(2, "a > 1", "b", 1)]))


def test_findings_read_like_sentences():
    m = model([F("day", max=90)], [O("refund", type="choice", choices=["Cash", "Credit"])],
              [R(1, "day <= 30", "refund", "'Cash'"), R(2, "day >= 30 and day < 40", "refund", "'Credit'"), R(3, "day > 45", "refund", "'Credit'")])
    titles = {f["kind"]: (f["about"], f["title"]) for f in find(m)}
    assert titles["conflict"] == ("Refund", "It says “Cash”. It also says “Credit”.")
    assert titles["gap"] == ("Refund", "It never says what happens from 40 to 45")
    assert show(Fraction("4401.9"), O("cash", unit="₹")) == "₹4,401.90" and show(Fraction("1.50"), F("hours", unit="hours")) == "1.5 hours"
