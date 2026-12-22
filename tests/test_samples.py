"""The full search on every sample. Each must finish with nothing undecided and find what is known to be there."""
import pytest

from loophole.findings import analyse
from loophole.samples import sample

KNOWN = {
    "job-offer": {("conflict", "A:5"), ("conflict", "A:6"), ("gap", "B:5"), ("cliff", "A:2"), ("splitting", "B:3"), ("one_sided", "A:4")},
    "health-insurance": {("conflict", "7"), ("gap", "9"), ("cliff", "3"), ("splitting", "2")},
    "scholarship": {("conflict", "9"), ("gap", "6"), ("cliff", "1"), ("honour", "7")},
    "refund-policy": {("conflict", "2"), ("conflict", "4"), ("splitting", "6"), ("honour", "4")},
    "expense-policy": {("gap", "5"), ("backwards", "4"), ("lockout", "6"), ("splitting", "2")},
    "cloud-contract": {("gap", "4"), ("lockout", "2"), ("lockout", "8")},
}


@pytest.mark.parametrize("name", KNOWN)
def test_sample(name):
    clauses, m = sample(name)
    res = analyse(m, clauses)
    assert res["stats"]["finished"] and not res["stats"]["unknown"] and not res["stats"]["dropped"]
    found = {(f["kind"], c) for f in res["findings"] for c in f["clauses"]}
    assert KNOWN[name] <= found
    assert len({f["key"] for f in res["findings"]}) == len(res["findings"])
