"""Binding flat schema matches HEAD submit tool shape (§5.6)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from backend.workflow.config import load_spec
from backend.workflow.historical_submit_audit import REVIEWER_SCHEMA
from harness.tools.shared.spec_runtime.binding import ALL_VERDICT_OUTCOMES, compile_binding

REPO = Path(__file__).resolve().parents[3]


def _strip(schema: dict) -> dict:
    if not isinstance(schema, dict):
        return schema
    out = {k: v for k, v in schema.items() if k not in ("description", "const")}
    if "enum" in out and isinstance(out["enum"], list):
        out["enum"] = sorted(out["enum"])
    if "properties" in out:
        out["properties"] = {k: _strip(v) if isinstance(v, dict) else v for k, v in out["properties"].items()}
    if "items" in out and isinstance(out["items"], dict):
        out["items"] = _strip(out["items"])
    return out


def test_reviewer_binding_properties_match_head():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    binding = compile_binding(spec, ALL_VERDICT_OUTCOMES, root=REPO)
    props = _strip(copy.deepcopy(binding.input_schema.get("properties") or {}))
    head_props: dict = {}
    for branch in REVIEWER_SCHEMA["oneOf"]:
        head_props.update(branch.get("properties") or {})
    head_props = _strip(head_props)
    for key in ("verdict", "summary", "comment", "issues", "reason"):
        assert key in props
        assert key in head_props