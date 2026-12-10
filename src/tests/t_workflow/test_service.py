"""WorkflowService + API takeover, FakeDriver and temp project only."""
from __future__ import annotations

from backend.workflow.config import ConfigError
from backend.workflow.service import WorkflowService
from tests.t_workflow.conftest import SPEC, make_workflow
from tests.t_workflow.fake_driver import FakeDriver


def _project(root):
    make_workflow(root, "demo", {"a": {"slots": {"note_md": "a/p.md"}}})


def _ok_driver(root):
    return FakeDriver(root)


def test_start_status_and_plan(wf_root):
    _project(wf_root)
    svc = WorkflowService(wf_root, driver_factory=_ok_driver)
    wfs = svc.workflows()
    assert wfs[0]["id"] == "demo" and wfs[0]["nodes"] == ["a"]
    card = wfs[0]["details"][0]
    assert card["produces"] == {"spec": SPEC, "slots": {"note_md": "a/p.md"}}
    assert card["orchestrator"] == "orchestrator" and card["agent_ids"] == ["writer", "reviewer"]
    assert card["agents"]["reviewer"]["write"] == []  # O5: no notes-dir write for non-writers
    assert card["agents"]["writer"]["write"] == ["workspace/artifacts/a/p.md", "workspace/runs/demo/a/writer/**"]
    assert sorted(card["agents"]["orchestrator"]["system_tools"]) == ["deliver", "node_status", "send"]
    svc.start("demo", plan_text="# 计划\n")
    svc.wait(10)
    st = svc.status()
    assert st["status"] == "completed", st
    assert st["nodes"][0]["status"] == "passed"
    assert (wf_root / ".local/plan/main_plan.yaml").read_text(encoding="utf-8") == "# 计划\n"
    # copied into workspace/input/plan on fresh start
    assert (wf_root / "workspace/input/plan/main_plan.yaml").read_text(encoding="utf-8") == "# 计划\n"


def test_empty_plan_and_unknown_workflow_rejected(wf_root):
    _project(wf_root)
    svc = WorkflowService(wf_root, driver_factory=_ok_driver)
    import pytest

    with pytest.raises(ValueError):
        svc.start("demo", plan_text="  ")
    with pytest.raises(ConfigError):
        svc.start("nope", plan_text="x")


class _BadPreflight(FakeDriver):
    def preflight(self, ws):
        return "401 api_key_expired"


def test_preflight_failure_is_fatal(wf_root):
    _project(wf_root)
    svc = WorkflowService(wf_root, driver_factory=lambda r: _BadPreflight(r))
    svc.start("demo", plan_text="x")
    svc.wait(10)
    st = svc.status()
    assert st["status"] == "failed" and "鉴权" in st["reason"]


def test_stop_during_last_turn_ends_stopped_and_cancels(wf_root):
    """Bug: a stop clicked during the final review turn was swallowed and the run completed."""
    import json
    import threading

    _project(wf_root)
    in_review, release = threading.Event(), threading.Event()

    class Driver(FakeDriver):
        cancelled = 0

        def cancel(self):
            Driver.cancelled += 1
            release.set()

    def on_turn(req):
        if req.agent == "orchestrator" and req.attempt == 3:  # the final deliver turn
            in_review.set()
            release.wait(10)

    svc = WorkflowService(wf_root, driver_factory=lambda r: Driver(r, on_turn=on_turn))
    svc.start("demo", plan_text="# 计划\n")
    assert in_review.wait(10)
    svc.stop()
    svc.wait(10)
    st = svc.status()
    assert st["status"] == "stopped", st
    assert st["nodes"][0]["status"] == "passed"  # the orchestrator's accepted deliver stands
    assert Driver.cancelled == 1
    kinds = [json.loads(line)["kind"] for line in
             (wf_root / "workspace/runs/_run/events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "stop_requested" in kinds and kinds[-1] == "run_end"
    assert '"status": "stopped"' in (wf_root / "workspace/runs/_run/events.jsonl").read_text(encoding="utf-8")


def test_model_preflight_failure_marks_first_node(wf_root):
    """Bug: preflight errors left every node pending with an empty node-error."""
    import json

    from backend.workflow.pi_driver import explain_model_error

    _project(wf_root)

    class Driver(FakeDriver):
        def preflight(self, ws):
            return explain_model_error("HTTP 429 Too Many Requests")

    svc = WorkflowService(wf_root, driver_factory=lambda r: Driver(r))
    svc.start("demo", plan_text="# 计划\n")
    svc.wait(10)
    st = svc.status()
    assert st["status"] == "failed"
    node = st["nodes"][0]
    assert node["status"] == "failed" and "429" in node["error"] and "限流" in node["error"]
    status = json.loads((wf_root / "workspace/runs/demo/a/status.json").read_text(encoding="utf-8"))
    assert status["reason"] == "model_preflight"
    ends = [json.loads(line) for line in (wf_root / "workspace/runs/_run/events.jsonl").read_text(
        encoding="utf-8").splitlines() if '"node_end"' in line]
    assert ends and ends[0]["reason"] == "model_preflight"
    assert "503" in explain_model_error("503 Service Unavailable")


def test_card_shows_resolved_default_model(wf_root, monkeypatch):
    _project(wf_root)
    svc = WorkflowService(wf_root, driver_factory=_ok_driver)
    assert svc.workflows()[0]["details"][0]["agents"]["writer"]["model"] == "未选择模型"
    monkeypatch.setattr(WorkflowService, "_default_model", lambda self: ("opencode-go/deepseek-v4.1-flash", "high"))
    a = svc.workflows()[0]["details"][0]["agents"]["writer"]
    assert (a["model"], a["thinking"], a["model_source"]) == ("opencode-go/deepseek-v4.1-flash", "high", "default")
