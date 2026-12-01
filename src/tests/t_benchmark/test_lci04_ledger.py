"""Offline T2/T3-04 ledger (P0b): first draft vs final, review fix/break, pools."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PATH = REPO / ".benchmark/scripts/lci04_ledger.py"


def _mod():
    spec = importlib.util.spec_from_file_location("lci04_ledger", PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _assistant(*calls: dict) -> dict:
    return {"type": "message", "role": "assistant", "tool_calls": list(calls)}


def _call(name: str, **arguments) -> dict:
    return {"id": "c", "name": name, "arguments": arguments}


def _result(tool: str, payload: dict) -> dict:
    return {"type": "tool_result", "tool_name": tool, "text": json.dumps(payload)}


def _write_session(root: Path, run_id: str, leaf: str, rows: list[dict]) -> None:
    d = root / ".local/runs" / run_id / "sessions" / leaf
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )


def _triage_fixture(tmp_path: Path, monkeypatch):
    m = _mod()
    monkeypatch.setattr(m, "REPO", tmp_path)
    wf = "lci-triage-04"
    deliverable = "workspace/artifacts/triage/triage.json"
    search = "mcp__pcfbench_ecoinvent__search_ecoinvent"
    _write_session(tmp_path, "r1", f"{wf}.executor.1", [
        _assistant(_call(search, keyword_queries=["fictive"], vector_queries=[])),
        _result(search, {"search_results": ["fictive a", "fictive b"]}),
        _assistant(_call("mcp__pcfbench_ecoinvent__inspect_ecoinvent", material_names=["fictive a"])),
        _assistant(_call("write", path=deliverable, content='{"should_map": false, "rationale": "x"}')),
        _assistant(_call("mcp__lca_harness__submit", status="done", summary="s", artifacts=[deliverable])),
        _assistant(_call("write", path=deliverable, content='{"should_map": true, "rationale": "y"}')),
        _assistant(_call("mcp__lca_harness__submit", status="done", summary="s2", artifacts=[deliverable])),
    ])
    _write_session(tmp_path, "r1", f"{wf}.reviewer.1", [
        _assistant(_call("mcp__lca_harness__submit", verdict="reject", issues=[])),
        _assistant(_call("mcp__lca_harness__submit", verdict="approve", comment="ok")),
    ])
    case_dir = tmp_path / "cases" / "case-1" / "truth"
    case_dir.mkdir(parents=True)
    (case_dir / "triage.json").write_text('{"should_map": true}', encoding="utf-8")
    result_dir = tmp_path / "res"
    (result_dir / "artifacts/triage").mkdir(parents=True)
    (result_dir / "artifacts/triage/triage.json").write_text(
        '{"should_map": true, "rationale": "y"}', encoding="utf-8"
    )
    row = {
        "case": "case-1", "run_id": "r1", "status": "completed", "result_dir": "res",
        "triage": {"correct": True},
    }
    return m, wf, row


def test_executor_trace_splits_drafts_by_done_submit(tmp_path, monkeypatch):
    m, wf, _row = _triage_fixture(tmp_path, monkeypatch)
    exe = m.executor_trace("r1", wf)
    assert [json.loads(d)["should_map"] for d in exe["drafts"]] == [False, True]
    assert exe["pool"] == ["fictive a", "fictive b"]
    assert exe["inspected"] == ["fictive a"]
    assert m.reviewer_trace("r1", wf)["verdicts"] == ["reject", "approve"]


def test_build_case_and_summary_count_review_fix(tmp_path, monkeypatch):
    m, wf, row = _triage_fixture(tmp_path, monkeypatch)
    rec = m.build_case(row, wf, tmp_path / "cases")
    assert rec["attempt_1_correct"] is False
    assert rec["final_correct"] is True
    assert rec["attempt_1_should_map"] is False and rec["final_should_map"] is True
    assert rec["n_reject"] == 1 and rec["pool_source"] == "transcript"
    summary = m.summarize(wf, [rec])
    assert summary["review_fixed"] == 1 and summary["review_broke"] == 0
    assert summary["confusion_final"] == {"tp": 1, "fp": 0, "tn": 0, "fn": 0}
    assert summary["confusion_attempt_1"] == {"tp": 0, "fp": 0, "tn": 0, "fn": 1}


def test_call_log_pool_preferred_over_transcript(tmp_path, monkeypatch):
    m, wf, row = _triage_fixture(tmp_path, monkeypatch)
    log = tmp_path / "res/runs/_run/notes" / wf / "executor/pcfbench_ecoinvent_calls.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text(
        json.dumps({"tool": "search_ecoinvent", "returned": [{"reference_product_name": "logged"}]})
        + "\n"
        + json.dumps({"tool": "inspect_ecoinvent", "material_names": ["logged"]})
        + "\n",
        encoding="utf-8",
    )
    rec = m.build_case(row, wf, tmp_path / "cases")
    assert rec["pool_source"] == "call_log"
    assert rec["executor_pool_size"] == 1 and rec["executor_inspected"] == ["logged"]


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
