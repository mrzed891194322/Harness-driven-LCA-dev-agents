"""Offline T2/T3-04 ledger (P0b): paired outcomes and pool recall."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PATH = REPO / ".benchmark/scripts/lci04_ledger.py"


def _mod():
    spec = importlib.util.spec_from_file_location("lci04_ledger", PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_paired_flips_and_mapping_recall(tmp_path, monkeypatch):
    m = _mod()
    wf = "lci-mapping-04"
    cur = [
        {"case": "a", "fabrication": {"n_items": 1, "exact_matches": 1}},
        {"case": "b", "fabrication": {"n_items": 1, "exact_matches": 0}},
        {"case": "c", "fabrication": {"n_items": 1, "exact_matches": 1}},
    ]
    base = [
        {"case": "a", "fabrication": {"n_items": 1, "exact_matches": 0}},
        {"case": "b", "fabrication": {"n_items": 1, "exact_matches": 1}},
        {"case": "c", "fabrication": {"n_items": 1, "exact_matches": 1}},
    ]
    flips = m.paired_flips(wf, cur, base)
    assert flips == {
        "both_right": 1, "wrong_to_correct": 1, "correct_to_wrong": 1,
        "both_wrong": 0, "unpaired": 0, "net_delta": 0,
    }
    cases = [
        {"attempt_1_correct": True, "final_correct": True, "n_reject": 0, "executor_pool_size": 3,
         "oracle_in_executor_pool": True, "oracle_in_any_pool": True},
        {"attempt_1_correct": False, "final_correct": False, "n_reject": 0, "executor_pool_size": 1,
         "oracle_in_executor_pool": False, "oracle_in_any_pool": True},
    ]
    s = m.summarize(wf, cases)
    assert s["oracle_recall_at_pool"] == 0.5
    assert s["oracle_recall_any_pool"] == 1.0
    assert s["top1_given_recalled"] == 1.0
