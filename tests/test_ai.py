"""The AI pipeline with a scripted stand-in for Claude: no network, no key."""
import json
import re
from types import SimpleNamespace

import pytest

from loophole import ai
from loophole.lang import ModelError
from loophole.model import Clause, Model

from test_engine import F, O, R, model

CLAUSES = [Clause(id="1", label="1", doc="Refunds", text="Returns within 30 days get a full refund (100%)."),
           Clause(id="2", label="2", doc="Refunds", text="Returns after 30 days get nothing (0%).")]


def rules(limit="<="):
    a, b = R(1, f"day {limit} 30", "refund", 100), R(2, "day > 30", "refund", 0)
    a.quote, b.quote = "within 30 days", "after 30 days get nothing"
    return [a, b]


def right():
    return model([F("day", max=90, unit="days")], [O("refund", unit="%")], rules())


class Script:
    """Hands out prepared replies in order and records what was asked."""
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **k):
        self.asked.append(json.loads(json.dumps(k, default=str)))
        r = self.replies.pop(0)
        r = r(k) if callable(r) else r
        stop, text = r if isinstance(r, tuple) else ("end_turn", r if isinstance(r, str) else r.model_dump_json())
        msg = SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])

        class Ctx:
            __enter__ = lambda s: s
            __exit__ = lambda s, *a: False
            get_final_message = lambda s: msg
        return Ctx()


def answer_from(m):
    """A reader who always agrees with model m."""
    def reply(k):
        text = k["messages"][-1]["content"][-1]["text"]
        ids = [(l.split(".")[0], int(l.split("Day: ")[1].split(" ")[0])) for l in text.split("Cases:\n")[1].splitlines()]
        return ai.Answers(answers=[ai.Answer(id=i, status="answered", value="100%" if d <= 30 else "0", quote="q") for i, d in ids])
    return reply


def last(it):
    return list(it)[-1]


def test_clean_translation_goes_straight_through():
    api = Script(right(), ai.RuleSet(rules=rules()), answer_from(right()))
    out = last(ai.translate(CLAUSES, api))
    assert out["model"] == right() and all(c["agrees"] for c in out["checks"]["cases"]) and not api.replies


def test_boundary_slip_is_caught_and_sent_back():
    wrong = right()
    wrong.rules = rules("<")
    api = Script(wrong, ai.RuleSet(rules=rules()), answer_from(right()), right(), answer_from(right()))
    out = last(ai.translate(CLAUSES, api))
    assert out["model"].rules[0].when == "day <= 30"
    assert "A second reader says 100%" in api.asked[3]["messages"][-1]["content"][0]["text"]


def test_mechanical_errors_are_sent_back():
    broken = right()
    broken.rules[0].when = "dya <= 30"
    api = Script(broken, right(), ai.RuleSet(rules=rules()), answer_from(right()))
    assert last(ai.translate(CLAUSES, api))["model"] == right()
    assert "`dya` is not a known fact" in api.asked[1]["messages"][-1]["content"][0]["text"]


@pytest.mark.parametrize("stop,words", [("refusal", "declined"), ("max_tokens", "ran out of room"), ("schema_enforcement_failed", "expected format")])
def test_bad_stops_become_clear_errors(stop, words):
    with pytest.raises(ai.AIError, match=words):
        list(ai.translate(CLAUSES, Script((stop, "{"), (stop, "{"))))


def test_fix_is_only_called_proved_when_it_is():
    m = right()
    m.rules[0].when = "day < 30"
    from loophole.findings import analyse
    gap = next(f for f in analyse(m, CLAUSES)["findings"] if f["kind"] == "gap")
    good = ai.Fix(clause="1", new_text="Returns within 30 days...", explanation="e", rules=[rules()[0]], remove=[])
    useless = ai.Fix(clause="1", new_text="x", explanation="e", rules=[], remove=[])
    assert ai.suggest(CLAUSES, m, gap, Script(useless, good)) == {"fix": good.model_dump(), "proved": True, "tries": 2}
    assert ai.suggest(CLAUSES, m, gap, Script(useless, useless, useless))["proved"] is False


def test_pasted_reply():
    assert ai.take_back("Sure!\n```json\n" + right().model_dump_json() + "\n```", Model) == right()
    for bad in ("no json here", "{}", "{oops}"):
        with pytest.raises(ModelError):
            ai.take_back(bad, Model)


def test_schema_requires_every_field_and_loses_none():
    schema = ai.strict(Model)
    for name, kind in (("Outcome", O("x")), ("Rule", rules()[0]), ("Fact", F("x"))):
        d = schema["$defs"][name]
        assert set(d["properties"]) == set(d["required"]) == set(kind.model_dump()) and d["additionalProperties"] is False
    assert not re.search(r'"default": (?!\{)', json.dumps(schema))
