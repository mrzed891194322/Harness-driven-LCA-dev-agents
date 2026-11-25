"""Provider connection errors get one T2/T3 flow retry after settle_guard is exhausted.

Offline: the driver returns the already-exhausted model_error. No model, no network.
"""
from __future__ import annotations

import json
from pathlib import Path

from backend.workflow import layout
from backend.workflow.config import load_spec, load_workflow
from backend.workflow.events import EventLog
from backend.workflow.inject import Injector
from backend.workflow.node_graph import (
    FLOW_CONNECTION_MAX_ATTEMPTS,
    NodeContext,
    NodeGraph,
)
from backend.workflow.pi_driver import CONNECTION_RETRY_DELAYS_S, MODEL_RETRY_DELAYS_S
from backend.workflow.turn import TurnResult
from tests.t_workflow.conftest import REPO

_CONN = TurnResult(
    submit=None,
    aborted=True,
    abort_reason="model_error",
    error="Connection error.",
)


def _artifact_body(rel: str) -> str:
    if "triage" in rel:
        return json.dumps({"should_map": True, "rationale": "offline stub"}, ensure_ascii=False)
    if "mapping" in rel:
        return json.dumps({"items": [{"process_name": "offline stub"}]}, ensure_ascii=False)
    return "{}"


def _handoff(artifact: str) -> dict:
    return {"status": "done", "summary": "handoff", "artifacts": [artifact]}


def _persist(req, submit: dict | None) -> Path | None:
    if submit is None:
        return None
    path = layout.node_dir(req.workspace, req.node.run_key) / req.agent / f"attempt_{req.attempt}" / "submit.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(submit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if submit.get("status") == "done":
        for rel in submit.get("artifacts") or []:
            target = layout.produce_target(req.workspace, req.node, str(rel).lstrip("/"))
            if target.suffix and not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(_artifact_body(rel), encoding="utf-8")
    return path


def _builder(ws: Path):
    inj = Injector(REPO, workspace=ws)

    def build(node, agent, attempt, feedback, specs, context=None):
        return inj(node, agent, attempt, feedback, specs, context or {})

    return build


class Script:
    def __init__(self, steps: list) -> None:
        self.steps = list(steps)
        self.reqs = []

    def run_turn(self, req):
        self.reqs.append(req)
        action = self.steps.pop(0)
        result = action(req) if callable(action) else action
        if isinstance(result, TurnResult) and result.submit and result.submit_path is None:
            result.submit_path = _persist(req, result.submit)
        return result


def _outcome(workflow: str, script: Script, ws: Path, monkeypatch):
    monkeypatch.setattr("backend.workflow.node_graph.review_claims_gate_errors", lambda *_a, **_k: [])
    _, nodes = load_workflow(REPO, workflow)
    node = nodes[0]
    ctx = NodeContext(
        workspace=ws,
        run_id="conn-flow",
        driver=script,
        prompt_builder=_builder(ws),
        specs={p.spec: load_spec(REPO, p.spec) for p in node.produces},
        events=EventLog(ws),
        host_checks=lambda _node: [],
        retry_interval=0,
        repo_root=REPO,
    )
    return NodeGraph(node, ctx).run(), node


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    return ws


def _events(ws: Path) -> list[dict]:
    path = ws / "runs" / "_run" / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _roles(script: Script) -> list[str]:
    return [req.agent for req in script.reqs]


def test_documented_budgets_are_not_a_product():
    provider_per_turn = len(MODEL_RETRY_DELAYS_S) + 1
    rpc_per_graph_attempt = len(CONNECTION_RETRY_DELAYS_S) + 1
    assert MODEL_RETRY_DELAYS_S == (10, 30, 60)
    assert CONNECTION_RETRY_DELAYS_S == (10, 30)
    assert FLOW_CONNECTION_MAX_ATTEMPTS == 2
    assert provider_per_turn * FLOW_CONNECTION_MAX_ATTEMPTS == 8
    assert rpc_per_graph_attempt * 2 == 6
    # The flow retry does not also apply the RPC waits inside the same return.
    assert provider_per_turn * rpc_per_graph_attempt * 2 != 8


def test_reviewer_connection_retries_once_then_approves(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "派写"}),
        TurnResult(submit=_handoff("triage/triage.json")),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审"}),
        _CONN,
        TurnResult(submit={"verdict": "approve", "comment": "ok"}),
        TurnResult(submit={"status": "done", "summary": "done", "artifacts": ["triage/triage.json"]}),
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "passed", outcome
    assert script.steps == []
    assert _roles(script).count("reviewer") == 2
    kinds = [event["kind"] for event in _events(ws)]
    assert "connection_flow_retry" in kinds
    assert "connection_flow_exhausted" not in kinds
    retry = next(event for event in _events(ws) if event["kind"] == "connection_flow_retry")
    assert retry["flow_attempt"] == 1 and retry["max_attempts"] == 2
    assert retry["error"] == "Connection error."
    assert retry["classification"] == "connection"
    assert retry["abort_reason"] == "model_error"


def test_reviewer_connection_second_failure_is_not_success(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    artifact = ws / "artifacts" / "triage" / "triage.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text('{"should_map": true, "rationale": "already on disk"}', encoding="utf-8")
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "派写"}),
        TurnResult(submit=_handoff("triage/triage.json")),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审"}),
        _CONN,
        _CONN,
        _CONN,
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "failed"
    assert outcome.code == "model_error"
    assert "no_submit" in outcome.reason
    assert "Connection error." in outcome.reason
    assert "flow_attempt=2/2" in outcome.reason
    assert "classification=connection" in outcome.reason
    assert _roles(script).count("reviewer") == 2
    assert len(script.steps) == 1
    assert artifact.is_file()
    exhausted = next(event for event in _events(ws) if event["kind"] == "connection_flow_exhausted")
    assert exhausted["flow_attempt"] == 2 and exhausted["error"] == "Connection error."


def test_orchestrator_connection_retries_once_then_continues(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        _CONN,
        TurnResult(submit={"status": "assign_executor", "summary": "派写"}),
        TurnResult(submit=_handoff("triage/triage.json")),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审"}),
        TurnResult(submit={"verdict": "approve", "comment": "ok"}),
        TurnResult(submit={"status": "done", "summary": "done", "artifacts": ["triage/triage.json"]}),
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "passed", outcome
    assert _roles(script)[:2] == ["orchestrator", "orchestrator"]
    assert script.reqs[0].attempt == 1 and script.reqs[1].attempt == 1


def test_auth_quota_capacity_and_timeout_do_not_flow_retry(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    for error in (
        "401 Unauthorized",
        "403 Forbidden",
        "HTTP 429 Too Many Requests",
        "RESOURCE_EXHAUSTED",
        "503 Service Unavailable",
        "overloaded",
        "timed out",
    ):
        script = Script([
            TurnResult(submit={"status": "assign_executor", "summary": "派写"}),
            TurnResult(submit=_handoff("mapping/mapping.json")),
            TurnResult(submit={"status": "assign_reviewer", "summary": "派审"}),
            TurnResult(submit=None, aborted=True, abort_reason="model_error", error=error),
            TurnResult(submit={"verdict": "approve", "comment": "should not run"}),
        ])
        outcome, _node = _outcome("lci-mapping-04", script, ws, monkeypatch)
        assert outcome.kind == "failed", error
        assert _roles(script).count("reviewer") == 1, error
        assert "connection_flow_retry" not in [event["kind"] for event in _events(ws)]
        assert len(script.steps) == 1


def test_fatal_auth_still_stops_without_flow_retry(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        TurnResult(submit=None, aborted=True, abort_reason="model_error", error="401 api_key_expired", fatal=True),
        TurnResult(submit={"status": "assign_executor", "summary": "should not run"}),
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "failed" and outcome.fatal
    assert _roles(script) == ["orchestrator"]
    assert len(script.steps) == 1


def test_t1_orchestrator_connection_does_not_flow_retry(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        _CONN,
        TurnResult(submit={"status": "assign_executor", "summary": "should not run"}),
    ])
    outcome, _node = _outcome("bom-extract-04", script, ws, monkeypatch)
    assert outcome.kind == "failed"
    assert outcome.code == "model_error"
    assert "flow_attempt" not in outcome.reason
    assert _roles(script) == ["orchestrator"]
    assert len(script.steps) == 1


def test_t2_executor_connection_does_not_flow_retry(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "派写"}),
        _CONN,
        _CONN,
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "failed"
    assert _roles(script) == ["orchestrator", "executor"]
    assert len(script.steps) == 1


def test_connection_flow_does_not_stack_a_third_graph_attempt(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        TurnResult(error="fetch failed"),
        _CONN,
        TurnResult(submit={"status": "assign_executor", "summary": "should not run"}),
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "failed"
    assert _roles(script).count("orchestrator") == 2
    assert len(script.steps) == 1


def test_reviewer_issues_survive_connection_retry(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    issue = "ISSUE-MARKER-连接重试后仍在"
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "第 1 轮"}),
        TurnResult(submit=_handoff("triage/triage.json")),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审"}),
        TurnResult(submit={
            "verdict": "reject",
            "issues": [{"where": "rationale", "problem": issue, "expected": "补证据"}],
        }),
        TurnResult(submit={"status": "assign_executor", "summary": "按问题返工"}),
        TurnResult(submit=_handoff("triage/triage.json")),
        TurnResult(submit={"status": "assign_reviewer", "summary": "复审"}),
        _CONN,
        _CONN,
    ])
    outcome, _node = _outcome("lci-triage-04", script, ws, monkeypatch)
    assert outcome.kind == "failed"
    executors = [req for req in script.reqs if req.agent == "executor"]
    assert issue in executors[1].prompt
    feedback = list(ws.rglob("round_*.md"))
    assert feedback
    assert any(issue in path.read_text(encoding="utf-8") for path in feedback)
    assert _roles(script).count("reviewer") == 3
