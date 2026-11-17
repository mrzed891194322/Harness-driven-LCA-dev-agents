"""Batch connection backoff and circuit breaker. No server, no rerun."""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PATH = REPO / ".benchmark" / "scripts" / "run_batch.py"


def _mod():
    spec = importlib.util.spec_from_file_location("run_batch_circuit", PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _conn_row(case: str) -> dict:
    return {
        "case": case,
        "status": "failed",
        "terminal_connection": True,
        "rate_limit": False,
        "notes": "no_submit: reviewer：Connection error.",
    }


def test_consecutive_connection_backoff_then_open_without_rerun():
    mod = _mod()
    circuit = mod.ConnectionCircuit(3, 30, 120)
    rate = 0
    rows = []
    sleeps: list[tuple[float, str]] = []
    decision = ""
    for index in range(6):
        if circuit.opened:
            break
        if rows:
            sleeps.extend(mod.inter_case_waits(
                pace_s=0, rate_streak=rate, rate_base_s=60, rate_max_s=300, circuit=circuit,
            ))
        row = _conn_row(f"c{index}")
        rows.append(row)
        rate, decision = mod.note_case_terminal(rate, circuit, row)
    assert [row["case"] for row in rows] == ["c0", "c1", "c2"]
    assert sleeps == [
        (30.0, "connection_backoff streak=1"),
        (60.0, "connection_backoff streak=2"),
    ]
    assert decision == "open"
    assert circuit.opened
    assert "consecutive_terminal_connection_errors" in circuit.reason
    assert circuit.streak == 3
    assert rate == 0
    assert circuit.not_started == []


def test_success_resets_connection_streak():
    mod = _mod()
    circuit = mod.ConnectionCircuit(3, 30, 120)
    rate, _ = mod.note_case_terminal(0, circuit, _conn_row("a"))
    assert circuit.streak == 1
    success = {"case": "b", "status": "completed", "terminal_connection": False, "rate_limit": False, "ops_ok": True}
    rate, decision = mod.note_case_terminal(rate, circuit, success)
    assert decision == "reset"
    assert circuit.streak == 0
    assert rate == 0
    rate, decision = mod.note_case_terminal(rate, circuit, _conn_row("c"))
    assert circuit.streak == 1
    assert decision == "connection"


def test_rate_limit_backoff_is_separate_from_connection():
    mod = _mod()
    circuit = mod.ConnectionCircuit(3, 30, 120)
    rate, _ = mod.note_case_terminal(0, circuit, _conn_row("a"))
    limited = {
        "case": "b",
        "status": "failed",
        "terminal_connection": False,
        "rate_limit": True,
        "notes": "rate_limit:429",
    }
    rate, decision = mod.note_case_terminal(rate, circuit, limited)
    assert decision == "reset"
    assert circuit.streak == 0
    assert rate == 1
    waits = mod.inter_case_waits(
        pace_s=0, rate_streak=rate, rate_base_s=60, rate_max_s=300, circuit=circuit,
    )
    assert waits == [(60.0, "rate_limit_backoff streak=1")]
    assert all("connection_backoff" not in why for _delay, why in waits)


def test_classifier_rejects_auth_quota_capacity_timeout_and_success():
    mod = _mod()
    errors = mod._connection_errors()
    assert errors.is_confirmed_connection_error("Connection error.")
    assert errors.is_confirmed_connection_error("fetch failed")
    assert errors.is_confirmed_connection_error("socket hang up")
    for text in (
        "401 Unauthorized",
        "403 Forbidden",
        "HTTP 429 Too Many Requests",
        "RESOURCE_EXHAUSTED",
        "quota exceeded",
        "capacity",
        "503 Service Unavailable",
        "overloaded",
        "timed out",
        "Connection error. HTTP 429",
    ):
        assert errors.is_confirmed_connection_error(text) is False, text
    failed = {"reason": "no_submit: reviewer：Connection error.", "nodes": [{"error": "Connection error."}]}
    assert errors.is_terminal_connection_failure(failed, success=False, rate_limit=False)
    assert errors.is_terminal_connection_failure(failed, success=True, rate_limit=False) is False
    assert errors.is_terminal_connection_failure(failed, success=False, rate_limit=True) is False
    assert errors.is_terminal_connection_failure(
        {"reason": "401 Unauthorized", "nodes": []}, success=False, rate_limit=False,
    ) is False
    # Tool-call ids live in events, which this excerpt does not read.
    assert "429" not in errors.connection_failure_excerpt(
        {"reason": "Connection error.", "nodes": [{"error": "Connection error."}]}
    )
