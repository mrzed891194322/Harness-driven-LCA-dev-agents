"""Replay gate conclusions against legacy reference paths (§5.5)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from backend.workflow import layout
from backend.workflow.checks import (
    host_produce_errors,
    produce_errors,
    review_claims_gate_errors,
    run_spec_checks,
)
from backend.workflow.config import Spec
from harness.tools.shared.spec_runtime.evaluate import evaluate_outputs


def _node(produces, node_id: str = "bom-extract-04"):
    return SimpleNamespace(produces=produces, requires=[], id=node_id, run_key=node_id, rev=0)


def _prod(spec: str, path: str = "bom/claims.json"):
    return SimpleNamespace(spec=spec, path=path, output="main")


def _best_check(**extra):
    base = {"id": "bom_claims_hard_warns", "load_knowledge": True, "checklist_from_run": True}
    base.update(extra)
    return base


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    return ws


def _write_claims(ws: Path, node, payload: dict) -> Path:
    path = layout.produce_target(ws, node, "bom/claims.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_replay_matches_legacy_produce_and_checks(tmp_path: Path):
    ws = _workspace(tmp_path)
    node = _node([_prod("s")])
    cl = layout.node_checklist_path(ws, node.run_key)
    cl.parent.mkdir(parents=True, exist_ok=True)
    cl.write_text(json.dumps({"items": ["steel frame mass"]}), encoding="utf-8")
    payload = {
        "claims": [
            {"claim_id": "a", "value": 1, "unit": "kg", "evidence": "1 kg", "text": "unrelated glass mass"},
            {"claim_id": "b", "value": 2, "unit": "kg", "evidence": "2 kg", "text": "steel frame mass"},
        ],
    }
    _write_claims(ws, node, payload)
    spec = Spec(id="best", prompt="p", schema_=None, checks=[_best_check()])
    specs = {"s": spec}
    legacy_schema = produce_errors(ws, node, specs)
    legacy_checks = run_spec_checks(ws, node, specs)
    legacy_host = host_produce_errors(ws, node, specs)
    combined = evaluate_outputs(ws, node, specs, schema=True, checks=True)
    checks_only = evaluate_outputs(ws, node, specs, schema=False, checks=True)
    assert combined == legacy_host
    assert checks_only == legacy_checks
    assert combined == legacy_schema + legacy_checks


def test_replay_review_claims_gate_via_provider(tmp_path: Path):
    ws = _workspace(tmp_path)
    node = _node([_prod("s")])
    cl = layout.node_checklist_path(ws, node.run_key)
    cl.parent.mkdir(parents=True, exist_ok=True)
    cl.write_text(json.dumps({"items": ["a"]}), encoding="utf-8")
    _write_claims(ws, node, {"claims": []})
    spec = Spec(id="best", prompt="p", schema_=None, checks=[_best_check()])
    specs = {"s": spec}
    legacy = review_claims_gate_errors(ws, node, specs)
    routed = evaluate_outputs(
        ws,
        node,
        specs,
        schema=False,
        checks=True,
        purpose="review_approve",
        review_approve_fn=review_claims_gate_errors,
    )
    assert routed == legacy