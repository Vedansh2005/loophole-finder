"""The rule model: what a document says, written as facts, outcomes and rules."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fact(Part):
    """Something about the situation that the rules look at."""
    name: str = Field(description="snake_case identifier")
    label: str = Field(description="Plain words, e.g. 'Annual family income'")
    type: Literal["number", "boolean", "choice"]
    unit: str = Field("", description="₹, $, %, days, months, or empty")
    min: float | None = Field(None, description="Smallest possible value (null means 0)")
    max: float | None = Field(None, description="Largest plausible value")
    step: float = Field(1, description="Smallest meaningful change: 1 for rupees or days, 0.1 or 0.01 for percentages")
    choices: list[str] = Field([], description="All options, for type choice")
    typical: str = Field(description="An ordinary value, e.g. '450000', 'false' or one of the choices")
    controlled_by: str = Field("", description="Party who can choose or time this, or empty if nobody can")
    splittable: bool = Field(False, description="True if one amount can be broken into several smaller ones (claims, purchases)")
    self_declared: bool = Field(False, description="True if the document takes the party's word for this and asks for no proof")


class Outcome(Part):
    """Something the rules decide."""
    name: str = Field(description="snake_case identifier")
    label: str
    type: Literal["number", "boolean", "choice"]
    unit: str = ""
    choices: list[str] = Field([], description="For type choice, ordered from worst to best for the party")
    party: str = Field("", description="Party whose interest this outcome matters to most")
    better: Literal["higher", "lower", "neither"] = Field("neither", description="What that party wants. true counts as higher")
    combine: Literal["one", "sum"] = Field("one", description="'sum' when every rule that applies adds to the total")
    default: str = Field("", description="Value when no rule applies, ONLY if the document makes that clear. Otherwise empty")
    mirror_of: str = Field("", description="Name of the matching outcome for the other party, e.g. notice each side must give")


class Rule(Part):
    id: str = Field(description="R1, R2, ...")
    clause: str = Field(description="Id of the clause this comes from")
    quote: str = Field(description="Exact words copied from that clause")
    title: str = Field(description="The rule in a few plain words")
    when: str = Field("true", description="Condition expression")
    outcome: str
    value: str = Field(description="Value expression")
    overrides: list[str] = Field([], description="Ids of rules this one beats when both apply")


class Assumption(Part):
    """Something always true, from common sense or from a clause that fixes a fact."""
    expr: str
    why: str
    clause: str = ""


class Expectation(Part):
    """What a reasonable reader expects; the engine looks for cases that break it."""
    fact: str
    outcome: str
    direction: Literal["up", "down"] = Field(description="How the outcome should move as the fact goes up")
    why: str


class Skipped(Part):
    clause: str
    why: str


class Model(Part):
    title: str
    kind: str = Field(description="e.g. Insurance policy, Offer letter")
    parties: list[str]
    facts: list[Fact]
    outcomes: list[Outcome]
    rules: list[Rule]
    assumptions: list[Assumption] = []
    expectations: list[Expectation] = []
    skipped: list[Skipped] = Field([], description="Clauses with no rule, and why")

    def fact(self, name):
        return next((f for f in self.facts if f.name == name), None)

    def outcome(self, name):
        return next((o for o in self.outcomes if o.name == name), None)

    def rule(self, rid):
        return next((r for r in self.rules if r.id == rid), None)


class Clause(Part):
    id: str
    label: str
    doc: str
    text: str


CURRENCY = "₹$€£¥"


def group(whole: int, indian: bool) -> str:
    s = str(whole)
    if not indian or len(s) <= 3:
        return f"{whole:,}"
    return re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", s[:-3]) + "," + s[-3:]


def show(value, item) -> str:
    """Human text for a value of a fact or outcome."""
    if value is None:
        return "nothing stated"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value
    unit = item.unit.strip()
    sign = "-" if value < 0 else ""
    value = round(abs(value), 2)
    whole = int(value)
    text = group(whole, unit == "₹")
    if value != whole:
        cents = f"{float(value - whole):.2f}"[1:]
        text += cents if unit in CURRENCY and unit else cents.rstrip("0")
    if unit in CURRENCY and unit:
        return f"{sign}{unit}{text}"
    if unit == "%":
        return f"{sign}{text}%"
    if value == 1 and unit.endswith("s"):
        unit = unit[:-1]
    return f"{sign}{text} {unit}".strip()
