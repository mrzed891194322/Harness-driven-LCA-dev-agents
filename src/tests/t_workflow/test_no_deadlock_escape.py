"""P5: default flows keep bounded back edges (on_exhausted path)."""
from __future__ import annotations

from backend.workflow.config import default_flow


def test_pair_reject_back_edge_has_max():
    edges = default_flow({"executor": 1, "reviewer": 1})["edges"]
    reject = next(e for e in edges if e.get("when") == "reject")
    assert reject["to"] == "executor" and reject.get("max") == 3