"""P5 stub: binding route enum matches enabled outcomes."""
from __future__ import annotations

from pathlib import Path

from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.binding import ALL_ARTIFACT_OUTCOMES, compile_binding

REPO = Path(__file__).resolve().parents[4]


def test_binding_route_enum_matches_outcomes():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    binding = compile_binding(spec, ALL_ARTIFACT_OUTCOMES, root=REPO)
    route = binding.route_field
    enum = binding.input_schema["properties"][route]["enum"]
    assert enum == sorted(binding.outcomes.keys())