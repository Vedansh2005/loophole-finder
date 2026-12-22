"""Worked examples: invented documents with a hand-checked translation, so the app works without an API key."""
import re
from pathlib import Path

from ..model import Model
from ..text import clauses_from

HERE = Path(__file__).parent
IDS = {  # each with the line that sells it on the start page
    "job-offer": "Leave on day 364 and pay back ₹2,00,000",
    "scholarship": "Earn ₹1 more and lose a ₹30,000 grant",
    "health-insurance": "A room ₹1 over the limit cuts the claim by ₹24,000",
    "expense-policy": "Drive 1 km more and get paid ₹392 less",
    "refund-policy": "Faulty sale item: it says full refund, and also no return",
    "cloud-contract": "The provider can cancel your refund by itself",
}


def sample(name: str):
    text = (HERE / f"{name}.txt").read_text("utf-8")
    parts = re.split(r"^=== (.+)$", text, flags=re.M)[1:]
    docs = [(parts[i].strip(), parts[i + 1].strip()) for i in range(0, len(parts), 2)]
    return clauses_from(docs), Model.model_validate_json((HERE / f"{name}.json").read_text("utf-8"))
