"""Claim F1 strict alignment and micro-F1 denominator tests."""

from __future__ import annotations

import importlib.util
import statistics
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SCORE_BATCH = REPO / ".benchmark" / "scripts" / "score_batch.py"
CLAIM_F1 = REPO / ".benchmark" / "bom" / "scorers" / "claim_f1.py"
CLAIM_F1_STRICT = REPO / ".benchmark" / "bom" / "scorers" / "claim_f1_strict.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_zero_pred_includes_gold_in_micro_denominator():
    sb = _load(SCORE_BATCH, "score_batch")
    cf1 = _load(CLAIM_F1, "claim_f1")
    cf1s = _load(CLAIM_F1_STRICT, "claim_f1_strict")
    gold = {"claims": [{"value": 1.0, "unit": "kg"}, {"text": "note only"}]}
    z = sb._zero_claim_row(
        claim_f1=cf1,
        claim_f1_strict=cf1s,
        gold=gold,
        reason="no_submit",
        subcategory="extract",
    )
    assert z["n_gold"] == 1
    assert z["ext_n_gold"] == 2
    assert z["strict_n_gold"] == 1
    assert z["matched"] == 0
    assert z["f1"] == 0.0
    summary = sb.aggregate(
        [
            {
                **z,
                "category": "bom",
                "subcategory": "extract",
                "case_id": "c1",
                "run_id": "r1",
                "model": "m",
                "workflow": "bom-extract-03",
            }
        ]
    )
    suite = summary["by_suite"]["bom/extract"]
    assert suite["micro_n_gold"] == 1
    assert suite["strict_micro_n_gold"] == 1
    assert suite["ext_micro_n_gold"] == 2
    assert suite["macro_f1"] == 0.0


def test_empty_unit_claim_in_strict_n_gold_and_match():
    cf1s = _load(CLAIM_F1_STRICT, "claim_f1_strict")
    gold = {
        "claims": [
            {"value": 42.0, "unit": ""},
            {"value": 1.0, "unit": "kg"},
        ]
    }
    pred = {"claims": [{"value": 42.0, "unit": ""}]}
    got = cf1s.score_claims(gold, pred)
    assert got["n_gold"] == 2
    assert got["n_pred"] == 1
    assert got["matched"] == 1
    assert got["recall"] == pytest.approx(0.5)


def test_extended_extra_mass_not_in_strict():
    cf1 = _load(CLAIM_F1, "claim_f1")
    cf1s = _load(CLAIM_F1_STRICT, "claim_f1_strict")
    gold = {"claims": [{"value": 1.0, "unit": "kg"}]}
    pred = {"claims": [{"value": 1000.0, "unit": "g"}]}
    assert cf1.score_claims(gold, pred)["matched"] == 1
    assert cf1s.score_claims(gold, pred)["matched"] == 0


def test_empty_both_extended_vs_strict():
    cf1 = _load(CLAIM_F1, "claim_f1")
    cf1s = _load(CLAIM_F1_STRICT, "claim_f1_strict")
    empty = {"claims": []}
    assert cf1.score_claims(empty, empty)["f1"] == 1.0
    assert cf1s.score_claims(empty, empty)["f1"] == 0.0


def test_run_claim_f1_micro_with_no_output_rows():
    sb = _load(SCORE_BATCH, "score_batch")
    cf1 = _load(CLAIM_F1, "claim_f1")
    cf1s = _load(CLAIM_F1_STRICT, "claim_f1_strict")
    gold = {"claims": [{"value": 2.0, "unit": "kg"}]}
    ext = cf1.score_claims(gold, gold)
    strict = cf1s.score_claims(gold, gold)
    hit: dict = {
        "category": "bom",
        "subcategory": "extract",
        "case_id": "c-hit",
        "run_id": "r1",
    }
    sb._apply_claim_f1_row(hit, ext=ext, strict=strict, scores={})
    miss = sb._zero_claim_row(
        claim_f1=cf1,
        claim_f1_strict=cf1s,
        gold=gold,
        reason="no_submit",
        subcategory="extract",
    )
    miss.update(
        {
            "category": "bom",
            "subcategory": "extract",
            "case_id": "c-miss",
            "run_id": "r2",
        }
    )
    suite = sb.aggregate([hit, miss])["by_suite"]["bom/extract"]
    assert suite["micro_n_gold"] == 2
    assert suite["macro_f1"] == statistics.mean([1.0, 0.0])
