import io
import json

import pytest
from fastapi.testclient import TestClient

from loophole import ai
from loophole.samples import sample
from loophole.server import app

from test_ai import CLAUSES, Script, answer_from, right, rules

api = TestClient(app, base_url="http://localhost")


def test_other_hosts_are_refused():
    assert TestClient(app, base_url="http://evil.example").get("/api/status").status_code == 400


def test_sample_case_and_moves():
    r = api.get("/api/sample/job-offer").json()
    assert r["findings"] and all(not x["issues"] for x in r["rules"])
    got = api.post("/api/case", json={"model": r["model"], "party": "Employee", "facts": {"day": 364, "leave_days": 5}}).json()
    answers = {x["name"]: x["answer"] for x in got["results"]}
    assert answers["repay"] == "₹2,00,000" and answers["notice_you"] == "90 days or 60 days"
    assert any(m["fact"] == "Leave taken in a row" and m["to"] == "3 days" for m in got["moves"])
    assert got["unsettled"] == 0
    assert api.get("/api/sample/..%2Fsecret").status_code == 404


def test_read_files_and_errors():
    import docx
    d, buf = docx.Document(), io.BytesIO()
    d.add_paragraph("1. We may change these terms at any time.")
    d.save(buf)
    r = api.post("/api/read", files=[("files", ("terms.docx", buf.getvalue()))], data={"text": "1. Refunds are at our sole discretion."})
    assert [c["id"] for c in r.json()["clauses"]] == ["A:1", "B:1"] and len(r.json()["findings"]) == 2
    for name, data in (("x.exe", b"MZ"), ("x.pdf", b"not a pdf"), ("x.docx", b"nope")):
        assert api.post("/api/read", files=[("files", (name, data))]).status_code == 422
    assert api.post("/api/read", data={"text": "  "}).json()["detail"].startswith("There is no text")


def test_chat_window_route_and_second_reading():
    clauses = [c.model_dump() for c in CLAUSES]
    p = api.post("/api/prompt/first", json={"clauses": clauses, "reply": ""}).json()["prompt"]
    assert "within 30 days" in p and '"overrides"' in p
    r = api.post("/api/import", json={"clauses": clauses, "reply": "```json\n" + right().model_dump_json() + "\n```"}).json()
    assert r["findings"][0]["kind"] == "cliff"
    second = json.dumps({"rules": [x.model_dump() for x in rules("<")]})
    d = api.post("/api/import", json={"clauses": clauses, "model": r["model"], "reply": second}).json()["differences"]
    assert d[0]["where"] == ["Day: exactly 30 days"]
    assert api.post("/api/import", json={"clauses": clauses, "reply": "sorry"}).status_code == 422


def test_translate_stream(monkeypatch):
    script = Script(right(), ai.RuleSet(rules=rules()), answer_from(right()), ai.Opinions(opinions=[]))
    monkeypatch.setattr(ai, "client", lambda: script)
    lines = [json.loads(l) for l in api.post("/api/translate", json={"clauses": [c.model_dump() for c in CLAUSES]}).text.splitlines()]
    assert lines[-1]["result"]["checks"]["cases"] and any("independently" in l.get("step", "") for l in lines)


def test_translate_without_credentials_explains_itself(monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    if ai.available():
        pytest.skip("this machine is signed in, so the call would be real")
    assert "error" in json.loads(api.post("/api/translate", json={"clauses": [c.model_dump() for c in CLAUSES]}).text.splitlines()[-1])


def test_every_sample_survives_the_wire():
    clauses, m = sample("refund-policy")
    r = api.post("/api/cases", json={"clauses": [c.model_dump() for c in clauses], "model": m.model_dump()}).json()
    assert r["cases"] and all(c["answer"] for c in r["cases"])
