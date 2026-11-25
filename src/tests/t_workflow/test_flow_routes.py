"""P5: default flow data files and trio executor handoff edges."""
from __future__ import annotations

import yaml
from pathlib import Path

from backend.workflow.config import default_flow

REPO = Path(__file__).resolve().parents[3]
FLOWS = REPO / "harness/workflows/flows"


def test_default_flow_reads_yaml_files():
    thin = default_flow({"executor": {}})
    pair = default_flow({"executor": {}, "reviewer": {}})
    trio = default_flow({"orchestrator": {}, "executor": {}, "reviewer": {}})
    assert thin == yaml.safe_load((FLOWS / "default-thin.yaml").read_text(encoding="utf-8"))
    assert pair == yaml.safe_load((FLOWS / "default-pair.yaml").read_text(encoding="utf-8"))
    assert trio == yaml.safe_load((FLOWS / "default-trio.yaml").read_text(encoding="utf-8"))


def test_trio_executor_routes_done_and_blocked_separately():
    edges = default_flow({"orchestrator": 1, "executor": 1, "reviewer": 1})["edges"]
    ex = [e for e in edges if e["from"] == "executor"]
    assert len(ex) == 2
    assert {e["when"] for e in ex} == {"done", "blocked"}
    assert all(e["to"] == "orchestrator" for e in ex)