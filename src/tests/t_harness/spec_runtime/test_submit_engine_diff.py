"""evaluate vs HEAD schemas.validate() (§5.6)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.workflow.config import load_spec
from harness.tools.mcp.submit import schemas
from harness.tools.shared.spec_runtime.binding import (
    ALL_ARTIFACT_OUTCOMES,
    ALL_VERDICT_OUTCOMES,
    compile_binding,
)
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate

REPO = Path(__file__).resolve().parents[4]
FIXTURES = REPO / "src/tests/fixtures/submits"


@pytest.mark.parametrize(
    "name,kind,edges",
    [
        ("artifact-done-valid.json", "artifact", ALL_ARTIFACT_OUTCOMES),
        ("artifact-blocked-valid.json", "artifact", ALL_ARTIFACT_OUTCOMES),
        ("artifact-done-missing-artifacts.json", "artifact", ALL_ARTIFACT_OUTCOMES),
        ("verdict-approve-valid.json", "verdict", ALL_VERDICT_OUTCOMES),
        ("verdict-reject-valid.json", "verdict", ALL_VERDICT_OUTCOMES),
    ],
)
def test_evaluate_matches_validate(name: str, kind: str, edges: list[str]):
    payload = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    if kind == "artifact":
        spec = load_spec(REPO, "harness/specs/orchestrate")
    else:
        spec = load_spec(REPO, "harness/specs/review-verdict")
    binding = compile_binding(spec, edges, root=REPO)
    ctx = {
        "artifacts_root": "/workspace/artifacts",
        "produces": [{"path": "bom/bom.json"}],
        "redo_targets": {"demo-write": ["bom/bom.json"]},
        "executor_last": {"status": "redo_upstream"},
    }
    dec = evaluate(binding, payload, ctx, check_files=False)
    legacy = schemas.validate(kind, payload, ctx, check_files=False)
    assert dec.ok == (legacy == []), {"evaluate": [f.msg for f in dec.findings], "validate": legacy}


def test_route_not_allowed_code():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    binding = compile_binding(spec, ["done", "blocked"], root=REPO)
    dec = evaluate(binding, {"status": "assign_executor", "summary": "x"}, {}, check_files=False)
    assert not dec.ok
    assert any(f.code == "route_not_allowed" for f in dec.findings)