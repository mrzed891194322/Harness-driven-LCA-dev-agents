"""Offline C4 counts workflow interventions across both event formats."""
import json
import subprocess
import sys
from pathlib import Path

SCORERS = Path(__file__).resolve().parents[3] / ".benchmark/bom/scorers"


def _score(tmp_path, *events):
    path = tmp_path / "events.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    return json.loads(subprocess.check_output([sys.executable, SCORERS / "c4_from_events.py", path]))


def test_writer_handoff_is_not_an_intervention(tmp_path):
    score = _score(tmp_path, {"kind": "submit", "status": "done"}, {"kind": "route", "when": "done"},
                   {"kind": "host_checks", "ok": True}, {"kind": "host_blocks_closed"}, {"kind": "render"})
    assert score["c4_if"] == 0


def test_retry_notifications_do_not_repeat_rejections(tmp_path):
    events = ["submit_rejected", "rejected_retry", "submit_rejected", "too_many_rejections"]
    assert _score(tmp_path, *({"kind": k} for k in events))["reject_count"] == 2


def test_review_route_counts_once_per_step(tmp_path):
    step = {"node": "review", "rev": 2, "step": 4}
    route = {**step, "kind": "route", "when": "reject"}
    submit = {**step, "kind": "submit", "verdict": "reject"}
    assert _score(tmp_path, submit, route)["reject_count"] == 1
    assert _score(tmp_path, submit, route, {**route, "rev": 3}, {**route, "node": "other"},
                  {**route, "step": 5}, {**route, "when": "checks_failed"})["reject_count"] == 5


def test_historical_routes_and_fixture_oracle(tmp_path):
    assert _score(tmp_path, {"kind": "route", "when": "reject"})["reject_count"] == 1
    output = subprocess.check_output([sys.executable, SCORERS / "score_case.py", "--mode", "score-only", "--self-check"])
    result = json.loads(output)
    assert len(result["cases"]) == 8
    assert result["self_check"] == {"ok": True, "mismatches": []}
