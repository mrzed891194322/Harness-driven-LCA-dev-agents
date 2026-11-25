"""evaluate vs HEAD schemas.validate() (§5.6): accept/reject + error code parity."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.workflow.config import load_spec
from backend.workflow.historical_submit_audit import validate_frozen_head_submit
from harness.tools.shared.spec_runtime.binding import (
    ALL_ARTIFACT_OUTCOMES,
    ALL_VERDICT_OUTCOMES,
    compile_binding,
)
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate
from tests.t_harness.spec_runtime.validate_error_code_map import (
    codes_from_findings,
    codes_from_validate_messages,
)

REPO = Path(__file__).resolve().parents[4]
FIXTURES = REPO / "src/tests/fixtures/submits"

CTX_ARTIFACT = {
    "artifacts_root": "/workspace/artifacts",
    "produces": [{"path": "bom/bom.json"}],
    "redo_targets": {"demo-write": ["bom/bom.json"]},
    "executor_last": {"status": "redo_upstream"},
}
CTX_VERDICT_OK = {
    "artifacts_root": "/workspace/artifacts",
    "executor_last": {"status": "redo_upstream"},
}
CTX_VERDICT_PENDING = {
    "artifacts_root": "/workspace/artifacts",
    "executor_last": {"status": "redo_upstream"},
}
CTX_VERDICT_NO_REDO = {
    "artifacts_root": "/workspace/artifacts",
    "executor_last": {"status": "done"},
}


CASES: list[tuple[str, str, list[str], str, dict]] = [
    ("artifact-done-valid.json", "artifact", ALL_ARTIFACT_OUTCOMES, "harness/specs/orchestrate", CTX_ARTIFACT),
    ("artifact-blocked-valid.json", "artifact", ALL_ARTIFACT_OUTCOMES, "harness/specs/orchestrate", CTX_ARTIFACT),
    ("artifact-done-missing-artifacts.json", "artifact", ALL_ARTIFACT_OUTCOMES, "harness/specs/orchestrate", CTX_ARTIFACT),
    ("artifact-redo-bad-target.json", "artifact", ALL_ARTIFACT_OUTCOMES, "harness/specs/orchestrate", CTX_ARTIFACT),
    ("artifact-redo-bad-artifact.json", "artifact", ALL_ARTIFACT_OUTCOMES, "harness/specs/orchestrate", CTX_ARTIFACT),
    ("artifact-route-invalid.json", "artifact", ["done", "blocked", "assign_executor"], "harness/specs/orchestrate", CTX_ARTIFACT),
    ("verdict-approve-valid.json", "verdict", ALL_VERDICT_OUTCOMES, "harness/specs/review-verdict", CTX_VERDICT_NO_REDO),
    ("verdict-reject-valid.json", "verdict", ALL_VERDICT_OUTCOMES, "harness/specs/review-verdict", CTX_VERDICT_NO_REDO),
    ("verdict-approve-redo-pending.json", "verdict", ALL_VERDICT_OUTCOMES, "harness/specs/review-verdict", CTX_VERDICT_PENDING),
    ("verdict-approve-redo-not-requested.json", "verdict", ALL_VERDICT_OUTCOMES, "harness/specs/review-verdict", CTX_VERDICT_NO_REDO),
]


def _assert_evaluate_validate_parity(
    kind: str,
    edges: list[str],
    spec_ref: str,
    payload: dict,
    ctx: dict,
) -> None:
    spec = load_spec(REPO, spec_ref)
    binding = compile_binding(spec, edges, root=REPO)
    dec = evaluate(binding, payload, ctx, check_files=False)
    legacy = validate_frozen_head_submit(kind, payload, ctx)
    assert dec.ok == (legacy == []), {
        "evaluate": [(f.code, f.msg) for f in dec.findings],
        "validate": legacy,
    }
    eval_codes = codes_from_findings(dec.findings)
    legacy_codes = codes_from_validate_messages(legacy)
    assert eval_codes == legacy_codes, {"evaluate": eval_codes, "mapped_validate": legacy_codes, "validate": legacy}


@pytest.mark.parametrize("name,kind,edges,spec_ref,ctx", CASES)
def test_evaluate_matches_validate(name: str, kind: str, edges: list[str], spec_ref: str, ctx: dict):
    payload = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    _assert_evaluate_validate_parity(kind, edges, spec_ref, payload, ctx)


def test_route_not_allowed_code():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    binding = compile_binding(spec, ["done", "blocked"], root=REPO)
    dec = evaluate(binding, {"status": "flying"}, {}, check_files=False)
    legacy = validate_frozen_head_submit("artifact", {"status": "flying"}, {})
    assert not dec.ok and legacy
    assert codes_from_findings(dec.findings) == codes_from_validate_messages(legacy) == {"route_not_allowed"}