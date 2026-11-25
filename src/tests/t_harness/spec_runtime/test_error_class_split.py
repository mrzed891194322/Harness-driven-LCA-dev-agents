"""P5 stub: protocol vs gate error_class (§3.6.3)."""
from __future__ import annotations

from pathlib import Path

from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.binding import ALL_ARTIFACT_OUTCOMES, compile_binding
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate

REPO = Path(__file__).resolve().parents[4]


def test_route_not_allowed_is_protocol():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    binding = compile_binding(spec, ALL_ARTIFACT_OUTCOMES, root=REPO)
    dec = evaluate(binding, {"status": "flying"}, {}, check_files=False)
    assert not dec.ok and dec.error_class == "protocol"


def test_redo_target_invalid_is_gate():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    binding = compile_binding(spec, ALL_ARTIFACT_OUTCOMES, root=REPO)
    payload = {
        "status": "redo_upstream",
        "target_node": "missing",
        "artifact": "x",
        "field": "f",
        "evidence": "e" * 20,
        "requested_change": "r" * 10,
    }
    dec = evaluate(binding, payload, {"redo_targets": {}}, check_files=False)
    assert not dec.ok and dec.error_class == "gate"