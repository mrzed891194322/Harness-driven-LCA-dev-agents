"""Explicit binding forbidden fields vs HEAD validate() (§3.6.3 L522)."""
from __future__ import annotations

import copy
from pathlib import Path

from backend.workflow.config import load_spec
from backend.workflow.historical_submit_audit import validate_frozen_head_submit
from harness.tools.shared.spec_runtime.binding import ALL_VERDICT_OUTCOMES, compile_binding
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate
from tests.t_harness.spec_runtime.validate_error_code_map import (
    codes_from_findings,
    codes_from_validate_messages,
)

REPO = Path(__file__).resolve().parents[4]

# HEAD ``validate()`` uses jsonschema ``additionalProperties: false`` on oneOf branches.
# It cannot distinguish §3.6.3 ``outcome_field_forbidden`` from generic schema rejection;
# mapped legacy codes stay ``outcome_field_missing`` (see validate_error_code_map module doc).


def _forbidden_binding():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    binding = compile_binding(spec, ALL_VERDICT_OUTCOMES, root=REPO)
    outcomes = copy.deepcopy(binding.outcomes)
    outcomes["approve"] = {**outcomes["approve"], "forbidden": ["issues"]}
    binding.outcomes = outcomes
    return binding


def test_outcome_field_forbidden_explicit_binding():
    binding = _forbidden_binding()
    payload = {
        "verdict": "approve",
        "summary": "ok",
        "issues": [{"where": "x", "problem": "p", "expected": "e"}],
    }
    dec = evaluate(binding, payload, {}, check_files=False)
    legacy = validate_frozen_head_submit("verdict", payload, {})
    assert not dec.ok
    assert legacy, "HEAD validate() must reject"
    assert codes_from_findings(dec.findings) == {"outcome_field_forbidden"}
    assert codes_from_validate_messages(legacy) == {"outcome_field_missing"}