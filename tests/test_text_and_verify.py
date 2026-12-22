from fractions import Fraction

from loophole import verify
from loophole.findings import Engine
from loophole.model import Clause
from loophole.text import clauses_from, numbers, split, wording
from loophole.verify import compare, grounding, test_cases as pick_cases

from test_engine import F, O, R, model


def test_split_keeps_numbering_and_every_word():
    text = "REFUNDS\n\n1. Returns within 30 days\nare refunded.\n1.1 Sale items are not.\n(a) Except faulty ones.\n\nThank you."
    cs = split(text, "Policy")
    assert [c.label for c in cs] == ["¶1", "1", "1.1", "1.1(a)", "¶2"]
    assert cs[1].text == "Returns within 30 days are refunded."


def test_two_documents_get_separate_ids():
    assert [c.id for c in clauses_from([("Offer", "1. Hello there"), ("Handbook", "1. Hello again")])] == ["A:1", "B:1"]


def test_numbers_in_words_and_indian_units():
    got = numbers("₹8,00,000 or 5 lakh, thirty (30) days, twenty-five percent, 1.5 crore, half")
    assert {Fraction(800000), Fraction(500000), Fraction(30), Fraction(25), Fraction(15000000), Fraction(1, 2)} <= got


def test_wording_scan():
    cs = split("1. The company may amend these terms at any time.\n2. Refunds are at our sole discretion under clause 9.\n3. Return items promptly.", "T")
    kinds = {f["kind"] for f in wording(cs)}
    assert kinds == {"goalposts", "discretion", "missing", "vague"}


def refund():
    return model([F("day", max=90), F("sale", "boolean")], [O("refund", unit="%")],
                 [R(1, "day <= 30 and not sale", "refund", 100), R(2, "day > 30 and not sale", "refund", 0), R(3, "sale", "refund", 0)])


def test_grounding_catches_invented_quotes_and_numbers():
    m = refund()
    clauses = [Clause(id="1", label="1", doc="d", text="Returns within thirty days get a full refund."), Clause(id="2", label="2", doc="d", text="After that, nothing."),
               Clause(id="3", label="3", doc="d", text="No refund on sale items."), Clause(id="4", label="4", doc="d", text="Have a nice day.")]
    m.rules[0].quote, m.rules[1].quote, m.rules[2].quote = "within thirty days", "after that, nothing", "sale goods excluded"
    g = grounding(m, clauses)
    assert g["rules"]["R1"] == [] and "not in that clause" in g["rules"]["R3"][0]
    assert g["rules"]["R2"] == [] and "comes from clause 1" in g["notes"]["R2"][0]
    m.rules[1].when = "day > 45 and not sale"
    assert "45" in grounding(m, clauses)["rules"]["R2"][0]
    assert g["coverage"][3]["state"] == "missed"


def test_cases_expose_every_single_slip():
    m = refund()
    picked = pick_cases(m)
    days = {(c["facts"]["day"], c["facts"]["sale"]) for c in picked["cases"]}
    assert {(30, False), (31, False)} <= days
    assert len(picked["cases"]) < picked["slips"]


def test_second_reading_disagreement_is_pinned_to_the_boundary():
    a, b = refund(), refund()
    b.rules[0].when, b.rules[1].when = "day < 30 and not sale", "day >= 30 and not sale"
    [d] = compare(a, b)["differences"]
    assert d["where"] == ["Day: exactly 30", "Sale: no"] and (d["first"], d["second"]) == ("100%", "0%")
    assert compare(a, refund()) == {"differences": [], "unsettled": []}


def test_samples_translate_cleanly_and_show_their_known_loopholes():
    from loophole.samples import IDS, sample
    from loophole.verify import Plan
    for name in IDS:
        clauses, m = sample(name)
        g = grounding(m, clauses)
        assert not Plan(m).errors and not any(g["rules"].values()) and all(c["state"] != "missed" for c in g["coverage"]), name


def test_running_out_of_time_is_reported_not_passed_off_as_agreement(monkeypatch):
    full = pick_cases(refund())
    monkeypatch.setattr(verify, "Engine", lambda *a, **k: Engine(*a, **{**k, "budget": -1}))
    short = pick_cases(refund())
    assert full["unsettled"] == 0 and short["cases"] == [] and short["unsettled"] >= full["slips"]
    assert compare(refund(), refund()) == {"differences": [], "unsettled": [o.label for o in refund().outcomes]}
