"""Read-only audit hooks against vendored PCFBench rows (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
EVAL = REPO / ".eval" / "data" / "pcfbench"
ORIG_EVAL = Path("/home/yuandu/Programming/202606-harness-agent-LCA/.eval/data/pcfbench")


def _rows(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


@pytest.mark.parametrize(
    "root",
    [
        pytest.param(EVAL, marks=pytest.mark.skipif(not (EVAL / "task3_mapping.jsonl").is_file(), reason="no local .eval")),
        pytest.param(ORIG_EVAL, marks=pytest.mark.skipif(not (ORIG_EVAL / "task3_mapping.jsonl").is_file(), reason="no ORIGINAL .eval")),
    ],
)
def test_task3_rows_have_expected_options_not_in_input_shape(root: Path) -> None:
    p = root / "task3_mapping.jsonl"
    if not p.is_file():
        pytest.skip(f"missing {p}")
    rows = _rows(p)
    assert len(rows) >= 100
    multi = sum(1 for r in rows if len((r.get("expected_output") or {}).get("options") or []) > 1)
    assert multi >= 1
    singleton = sum(1 for r in rows if len((r.get("expected_output") or {}).get("options") or []) == 1)
    assert singleton >= 50


def test_picklist_count_matches_pcfbench_pin() -> None:
    pick = REPO / ".benchmark" / "lci" / "pcfbench_official" / "ecoinvent_picklist.jsonl"
    n = sum(1 for line in pick.read_text(encoding="utf-8").splitlines() if line.strip())
    assert n >= 2571
