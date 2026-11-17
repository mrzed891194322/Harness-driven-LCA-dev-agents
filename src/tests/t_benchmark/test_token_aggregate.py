"""Token totals keep unknown fields out of the sum."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
PATH = REPO / ".benchmark" / "scripts" / "token_aggregate.py"


def _mod():
    spec = importlib.util.spec_from_file_location("token_aggregate", PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_unavailable_sum_used_to_raise_and_now_stays_unknown():
    rows = [{"tokens": {"input": "unavailable", "output": 4}}]
    with pytest.raises(TypeError):
        sum((row.get("tokens") or {}).get("input", 0) for row in rows)
    field = _mod().aggregate_token_rows(rows, keys=("input", "output"))["fields"]
    assert field["input"]["known"] is None
    assert field["input"]["unknown"] == 1
    assert field["input"]["complete"] is False
    assert field["output"]["known"] == 4
    assert field["output"]["complete"] is True


def test_mixed_numeric_missing_and_unavailable_is_not_a_complete_total():
    rows = [
        {"tokens": {"input": 10, "output": 2}},
        {"tokens": {"input": "unavailable", "output": None}},
        {"tokens": {"output": 5}},
        {},
    ]
    agg = _mod().aggregate_token_rows(rows, keys=("input", "output"))
    assert agg["complete"] is False
    assert agg["fields"]["input"] == {
        "known": 10,
        "unknown": 3,
        "observed": 1,
        "coverage": 0.25,
        "complete": False,
    }
    assert agg["fields"]["output"]["known"] == 7
    assert agg["fields"]["output"]["unknown"] == 2
    assert agg["fields"]["output"]["complete"] is False


def test_all_unknown_does_not_become_zero():
    rows = [
        {"tokens": {"input": "unavailable"}},
        {"tokens": {}},
        {"tokens": {"input": True}},
    ]
    field = _mod().aggregate_token_rows(rows, keys=("input",))["fields"]["input"]
    assert field["known"] is None
    assert field["known"] != 0
    assert field["unknown"] == 3
    assert field["coverage"] == 0
    assert field["complete"] is False


def test_all_numeric_is_complete():
    rows = [{"tokens": {"input": 1}}, {"tokens": {"input": 2}}]
    agg = _mod().aggregate_token_rows(rows, keys=("input",))
    assert agg["complete"] is True
    assert agg["fields"]["input"]["known"] == 3
    assert agg["fields"]["input"]["unknown"] == 0
    assert agg["fields"]["input"]["coverage"] == 1


def test_attach_rollup_omits_mean_until_complete():
    mod = _mod()
    partial = {}
    mod.attach_token_rollup(partial, [{"tokens": {"input": "unavailable", "output": 8}}])
    assert partial["tokens_total"]["complete"] is False
    assert partial["tokens_mean"]["input"] is None
    assert partial["tokens_mean"]["output"] == 8
    assert partial["tokens_total"]["fields"]["output"]["known"] == 8
    complete = {}
    mod.attach_token_rollup(
        complete,
        [{"tokens": {"input": 2, "output": 4, "cache_read": 1, "cache_write": 1}}],
        keys=("input", "output", "cache_read", "cache_write"),
    )
    assert complete["tokens_total"]["complete"] is True
    assert complete["tokens_mean"]["input"] == 2
