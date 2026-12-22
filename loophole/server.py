"""Local web server. It keeps nothing: the browser holds the document and sends it with each request."""
import json
from pathlib import Path
from typing import Literal

import anthropic
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import ai, lang
from .findings import RANK, Engine, analyse, plain
from .lang import ModelError
from .logic import assumptions_hold, load, run
from .model import Clause, Model, show
from .samples import IDS, sample
from .text import clauses_from, read_file, wording
from .verify import compare, grounding, parse_case, test_cases

WEB = Path(__file__).parent / "web"
MAX_FILE = 15_000_000

app = FastAPI(title="Loophole Finder", docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])  # stops other sites reaching in by DNS tricks


@app.exception_handler(ModelError)
@app.exception_handler(ValueError)
@app.exception_handler(ai.AIError)
def plain_error(_: Request, e: Exception):
    return JSONResponse({"detail": str(e)}, status_code=422)


class Doc(BaseModel):
    clauses: list[Clause]


class Job(Doc):
    model: Model


class CaseJob(BaseModel):
    model: Model
    facts: dict[str, bool | float | str]
    party: str = ""


class Reply(Doc):
    reply: str
    model: Model | None = None


class Finding(Job):
    finding: dict


def report(clauses: list[Clause], m: Model) -> dict:
    res = analyse(m, clauses)
    plan, g = load(m), grounding(m, clauses)
    rules = [{"id": r.id, "clause": r.clause, "title": r.title, "quote": r.quote, "outcome": m.outcome(r.outcome).label, "says": lang.says(plan.value[r.id], m.outcome(r.outcome), m),
              "when": lang.english(plan.when[r.id], m), "overrides": r.overrides, "issues": g["rules"][r.id], "notes": g["notes"][r.id]} for r in m.rules]
    findings = sorted(res["findings"] + wording(clauses), key=lambda f: RANK[f["severity"]])
    return {"clauses": [c.model_dump() for c in clauses], "model": m.model_dump(), "findings": findings, "stats": res["stats"],
            "rules": rules, "coverage": g["coverage"]}


@app.get("/api/status")
def status():
    return {"ai": ai.available(), "samples": [{"id": i, "title": m.title, "kind": m.kind, "teaser": IDS[i]} for i in IDS for c, m in [sample(i)]]}


@app.get("/api/sample/{name}")
def get_sample(name: str):
    if name not in IDS:
        raise HTTPException(404, "No such sample")
    return report(*sample(name))


@app.post("/api/read")
async def read(files: list[UploadFile] = File([]), text: str = Form("")):
    docs = []
    for f in files:
        data = await f.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError(f"{f.filename} is larger than 15 MB.")
        docs.append(((f.filename or "Document").rsplit(".", 1)[0], read_file(f.filename or "", data)))
    if text.strip():
        docs.append(("Pasted text", text))
    clauses = clauses_from(docs)
    if not clauses:
        raise ValueError("There is no text to check. Paste a document or choose a file.")
    return {"clauses": [c.model_dump() for c in clauses], "findings": sorted(wording(clauses), key=lambda f: RANK[f["severity"]])}


@app.post("/api/translate")
def translate(doc: Doc):
    def lines():
        try:
            for event in ai.translate(doc.clauses):
                if "model" in event:
                    yield json.dumps({"step": "Searching for loopholes"}) + "\n"
                    result = report(doc.clauses, event["model"]) | {"checks": event["checks"]}
                    yield json.dumps({"step": "Arguing against each finding"}) + "\n"
                    try:
                        opinions = ai.review(doc.clauses, result["findings"])
                    except ai.AIError:
                        opinions = {}  # the findings are already proved; this is a second opinion on top
                    for f in result["findings"]:
                        f["opinion"] = opinions.get(f["key"])
                    event = {"result": result}
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except (ai.AIError, ModelError) as e:
            yield json.dumps({"error": str(e)}, ensure_ascii=False) + "\n"
        except anthropic.AnthropicError as e:
            yield json.dumps({"error": f"Claude could not be used: {e}"}) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/analyse")
def analyse_model(job: Job):
    return report(job.clauses, job.model)


@app.post("/api/cases")
def cases(job: Job):
    return test_cases(job.model, job.clauses)


@app.post("/api/case")
def one_case(job: CaseJob):
    plan = load(job.model)
    case = parse_case(job.model, job.facts)
    eng = Engine(plan)
    results = []
    for name, r in run(plan, case).items():
        o = job.model.outcome(name)
        results.append({"name": name, "label": o.label, "answer": eng.answer(o, r), "status": r["status"], "rules": r["rules"],
                        "final": name in plan.terminal, "party": o.party})
    moves = eng.moves(case, job.party) if job.party else []
    return {"results": results, "moves": moves, "unsettled": eng.unknown, "possible": assumptions_hold(plan, case), "facts": {k: plain(v) for k, v in case.items()}}


@app.post("/api/prompt/{step}")
def prompt(step: Literal["first", "second"], doc: Reply):
    return {"prompt": ai.handover(doc.clauses, doc.model if step == "second" else None)}


@app.post("/api/import")
def import_reply(r: Reply):
    """Take a translation made in a chat window. With `model`, the reply is a second reading to compare."""
    if r.model:
        second = ai.with_rules(r.model, ai.take_back(r.reply, ai.RuleSet).rules)
        return compare(r.model, second, r.clauses)
    return report(r.clauses, ai.take_back(r.reply, Model))


@app.post("/api/fix")
def fix(job: Finding):
    return ai.suggest(job.clauses, job.model, job.finding)


@app.get("/")
def home():
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB))
