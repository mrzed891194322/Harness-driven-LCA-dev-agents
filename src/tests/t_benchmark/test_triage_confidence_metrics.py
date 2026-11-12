"""Triage scorer confidence / Brier."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
TRIAGE = REPO / ".benchmark" / "lci" / "scorers" / "triage_accuracy.py"


def _mod():
    spec = importlib.util.spec_from_file_location("triage_accuracy", TRIAGE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_brier_and_mean_confidence() -> None:
    tri = _mod()
    gold = {"should_map": True, "candidate_name": "case"}
    pred = {"should_map": True, "confidence": 0.9, "candidate_name": "case"}
    out = tri.score_triage(gold, pred)
    assert out["mean_confidence"] == 0.9
    assert out["brier"] == 0.01
    wrong = {"should_map": False, "confidence": 0.9, "candidate_name": "case"}
    out2 = tri.score_triage(gold, wrong)
    assert out2["brier"] == 0.81
