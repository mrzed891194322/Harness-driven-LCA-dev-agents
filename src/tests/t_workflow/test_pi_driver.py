"""PiDriver against a fake runtime (no pi process, temp project only)."""
from __future__ import annotations

import json
import os
import asyncio
import sys
from pathlib import Path

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_node
from backend.workflow.pi_driver import (
    CONNECTION_RETRY_DELAYS_S,
    MODEL_RETRY_DELAYS_S,
    PiDriver,
    is_auth_error,
    is_connection_error,
    is_transient_error,
)
from backend.workflow.runner import TurnRequest
from backend.workflow.node_graph import write_control_context
from tests.t_workflow.conftest import REPO, install_stub_plugin, make_workflow

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


class FakeRuntime:
    def __init__(self, submit=None, result=None, raise_on=None):
        self.calls: list[tuple[str, dict]] = []
        self.submit = submit
        self.result = result or {"status": "ok", "text": "done", "outcome": {"stop_reason": "stop"}}
        self.raise_on = raise_on

    def request(self, method, params=None, *, timeout=0):
        self.calls.append((method, params or {}))
        if method == self.raise_on:
            raise RuntimeError("401 api_key_expired")
        if method == "session.run_turn" and self.submit is not None:
            spec = next(p["launch_spec"] for m, p in reversed(self.calls)
                        if p.get("launch_spec", {}).get("session_key") == params["session_key"])
            env = spec["mcp_bindings"]["harness_control"]["env"]
            raw_bytes = json.dumps(self.submit, ensure_ascii=False).encode("utf-8")
            f = Path(env["WORKFLOW_SUBMIT_FILE"])
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(raw_bytes)
            from harness.tools.harness_control.control import accepted_record

            context = Path(env["WORKFLOW_CONTROL_CONTEXT"])
            record = accepted_record(context, json.loads(context.read_text(encoding="utf-8"))["round"])
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_bytes(raw_bytes)
        return self.result


def _setup(root: Path, **agent_extra):
    install_stub_plugin(
        root, "control_openlca",
        readonly=["health_check"], write=["import_lci"], deny=["cleanup_output"],
    )
    make_workflow(root, "t-wf", {"n1": {"slots": {"note_md": "out/p.md"}, "agents": {
        "orchestrator": {"kind": "orchestrator"},
        "executor": {"kind": "worker", "writes": ["note_md"], "tools": ["control_openlca"]},
        "reviewer": {"kind": "reviewer", "tools": ["control_openlca"]}}}})
    node = load_node(root, "t-wf", "n1")
    cfg = node.agent("executor")
    node._cfgs = {**node._cfgs, "executor": cfg.model_copy(update={"thinking": "high"})}  # GUI per-agent thinking
    return node


def _req(root, node, agent="executor", rnd=1, resume=False, run_id="run12345"):
    storage = root / "workspace/tmp/pi-workflow" / run_id / f"t-wf__n1.{agent}"
    ctx = write_control_context(root, node, agent, rnd, storage, workspace=root / "workspace")
    return TurnRequest(node=node, agent=agent, attempt=rnd, prompt="做事", workspace=root / "workspace",
                       run_id=run_id, session_key=f"t-wf/n1.{agent}", resume=resume,
                       extra={"system": "SYS", "control_context_path": str(ctx), "storage_dir": str(storage)})


def test_default_thinking_applies_when_agent_has_none(wf_root):
    from backend.core.agents.assignment_models import load_default_thinking, save_default_thinking

    node = _setup(wf_root)
    assert save_default_thinking(wf_root, "low") == "low"
    d = PiDriver(wf_root, MODEL, runtime=FakeRuntime())
    reviewer, _ = d.launch_spec(_req(wf_root, node, agent="reviewer"))
    executor, _ = d.launch_spec(_req(wf_root, node, agent="executor"))
    assert reviewer.model_profile.parameters["thinking"] == "low"
    assert executor.model_profile.parameters["thinking"] == "high"
    assert save_default_thinking(wf_root, "") == ""
    assert load_default_thinking(wf_root) == ""
    try:
        save_default_thinking(wf_root, "max")
    except ValueError as exc:
        assert "思考" in str(exc)
    else:
        raise AssertionError("max should be rejected")


def test_launch_spec_tools_scopes_and_mcp(wf_root):
    node = _setup(wf_root)
    contract = Path("harness/tools/control_openlca/harness.yaml")
    (wf_root / contract).write_bytes((REPO / contract).read_bytes())
    runtime = FakeRuntime(submit={"status": "done", "summary": "s", "artifacts": ["out/p.md"]})
    d = PiDriver(wf_root, MODEL, runtime=runtime)
    spec, submit = d.launch_spec(_req(wf_root, node))
    pol = spec.permission_policy
    assert "bash" not in pol.allowed_tools and pol.deny_shell
    assert "mcp__harness_control__send" in pol.allowed_tools
    assert "mcp__control_openlca__import_lci" in pol.allowed_tools
    assert not any("cleanup_output" in t for t in pol.allowed_tools)
    assert spec.mcp_bindings["control_openlca"]["command"] == sys.executable
    assert spec.mcp_bindings["control_openlca"]["exposure"] == "direct"
    assert any(g.endswith("artifacts/out/p.md") for g in pol.allowed_write_globs)  # O7: exact file
    assert not any(g.endswith("artifacts/out/**") for g in pol.allowed_write_globs)
    assert any("artifacts/plan" in g for g in pol.denied_write_globs)
    assert spec.system_sections[0].content == "SYS"
    assert spec.model_profile.parameters["thinking"] == "high"
    assert submit.name == "submit.json"
    result = d.run_turn(_req(wf_root, node))
    assert not result.error and result.submit["status"] == "done"
    rspec, _ = d.launch_spec(_req(wf_root, node, agent="reviewer"))
    rt = rspec.permission_policy.allowed_tools
    assert "edit" not in rt and "mcp__control_openlca__health_check" in rt
    assert "mcp__harness_control__send" in rt and "mcp__harness_control__deliver" not in rt
    assert "mcp__control_openlca__import_lci" not in rt


def test_turn_reads_submit_and_reuses_live_session(wf_root):
    node = _setup(wf_root)
    rt = FakeRuntime(submit={"status": "done", "summary": "s", "artifacts": ["out/p.md"]})
    d = PiDriver(wf_root, MODEL, runtime=rt)
    res = d.run_turn(_req(wf_root, node))
    assert res.submit["status"] == "done" and not res.error and not res.fatal
    res2 = d.run_turn(_req(wf_root, node, rnd=2, resume=True))
    assert res2.submit["status"] == "done"
    assert (wf_root / "workspace/runs/t-wf/n1/executor/attempt_2/submit.json").is_file()
    methods = [m for m, _ in rt.calls]
    assert methods.count("session.create") == 1 and methods.count("session.run_turn") == 2


def test_resume_restores_tools_from_new_launch_spec(wf_root):
    """After a host restart the session file exists but is not live: resume with full tools."""
    node = _setup(wf_root)
    d = PiDriver(wf_root, MODEL, runtime=FakeRuntime())
    spec, _ = d.launch_spec(_req(wf_root, node, resume=True))
    sf = Path(spec.session_storage["session_file"])
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_text("{}\n")
    rt = FakeRuntime(submit={"status": "done", "summary": "s", "artifacts": ["out/p.md"]})
    d2 = PiDriver(wf_root, MODEL, runtime=rt)
    d2.run_turn(_req(wf_root, node, resume=True))
    method, params = rt.calls[0]
    assert method == "session.resume"
    tools = params["launch_spec"]["permission_policy"]["allowed_tools"]
    assert "mcp__harness_control__send" in tools and "mcp__control_openlca__import_lci" in tools
    assert set(params["launch_spec"]["mcp_bindings"]) == {"harness_control", "control_openlca"}


def test_auth_error_is_fatal_and_aborted_is_reported(wf_root):
    node = _setup(wf_root)
    res = PiDriver(wf_root, MODEL, runtime=FakeRuntime(raise_on="session.create")).run_turn(_req(wf_root, node))
    assert res.fatal and "401" in res.error
    rt = FakeRuntime(result={"status": "ok", "outcome": {"stop_reason": "error",
                                                         "error_message": "401 Unauthorized"}})
    assert PiDriver(wf_root, MODEL, runtime=rt).run_turn(_req(wf_root, node)).fatal
    rt = FakeRuntime(result={"status": "ok", "outcome": {"stop_reason": "aborted"}})
    res = PiDriver(wf_root, MODEL, runtime=rt).run_turn(_req(wf_root, node))
    assert res.aborted and res.submit is None and not res.fatal
    assert is_auth_error("api_key_expired") and not is_auth_error("timeout")


def test_preflight(wf_root):
    ok = PiDriver(wf_root, MODEL, runtime=FakeRuntime()).preflight(wf_root / "workspace")
    assert ok is None
    bad = PiDriver(wf_root, MODEL, runtime=FakeRuntime(raise_on="session.run_turn"))
    assert "401" in bad.preflight(wf_root / "workspace")
    log = (wf_root / "workspace/runs/_run/events.jsonl").read_text()
    assert '"model_preflight"' in log


def test_preflight_retries_transient_errors_only(wf_root):
    class Flaky(FakeRuntime):
        def __init__(self, fails):
            super().__init__()
            self.fails = fails
            self.turns = 0

        def request(self, method, params=None, *, timeout=0):
            if method == "session.run_turn":
                self.turns += 1
                if self.turns <= self.fails:
                    raise RuntimeError("Connection error.")
            return super().request(method, params, timeout=timeout)

    waits = []
    d = PiDriver(wf_root, MODEL, runtime=Flaky(2))
    d._sleep = waits.append
    assert d.preflight(wf_root / "workspace") is None
    assert waits == [10, 30]
    d = PiDriver(wf_root, MODEL, runtime=Flaky(5))
    d._sleep = lambda _s: None
    assert "Connection error" in d.preflight(wf_root / "workspace")
    d = PiDriver(wf_root, MODEL, runtime=FakeRuntime(raise_on="session.run_turn"))  # 401: no retry
    d._sleep = lambda _s: (_ for _ in ()).throw(AssertionError("auth errors must not retry"))
    assert "401" in d.preflight(wf_root / "workspace")
    assert is_transient_error("fetch failed") and not is_transient_error("401 Unauthorized")


def test_control_server_lists_role_specific_tools(wf_root, monkeypatch):
    """D20: orchestrator sees send/deliver/node_status; sub-agents only send (+ spec helpers for writers)."""
    from harness.tools.harness_control.main import create_server, send

    node = _setup(wf_root)
    driver = PiDriver(wf_root, MODEL, runtime=FakeRuntime())
    expect = {"orchestrator": {"send", "deliver", "node_status"},
              "executor": {"send", "spec_inspect", "spec_validate"}, "reviewer": {"send"}}
    for role, tools in expect.items():
        spec, live = driver.launch_spec(_req(wf_root, node, agent=role))
        for k, v in spec.mcp_bindings["harness_control"]["env"].items():
            monkeypatch.setenv(k, v)
        handler = create_server()._request_handlers["tools/list"].handler
        names = {tool.name for tool in asyncio.run(handler(None, None)).tools}
        assert names == tools, role
    reply = send({"to": "orchestrator", "intent": "report", "body": "完成"})
    assert reply["accepted"], reply
    assert json.loads(live.read_bytes())["message"]["to"] == "orchestrator"


def test_mcp_not_ready_is_its_own_reason(wf_root):
    node = _setup(wf_root)
    rt = FakeRuntime(result={"status": "error", "message": "MCP 服务未就绪（90 秒内未注册任何工具）：submit"})
    res = PiDriver(wf_root, MODEL, runtime=rt).run_turn(_req(wf_root, node))
    assert res.submit is None and res.abort_reason == "mcp_not_ready" and not res.fatal


class StreamingRuntime(FakeRuntime):
    """Streams a model_retry entry during run_turn, like pi-runtime's turn.event, then reports it again in the log."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.handlers = []
        self.log_at_stream = None

    def add_event_handler(self, h):
        self.handlers.append(h)

    def remove_event_handler(self, h):
        self.handlers.remove(h)

    def request(self, method, params=None, *, timeout=0):
        if method == "session.run_turn":
            key = params["session_key"]
            for h in list(self.handlers):
                h("turn.event", {"session_key": key, "kind": "settle", "settle_kind": "model_retry",
                                 "detail": "1/3 after 10s: 503", "ts": "T1"})
            self.log_at_stream = self.events_file.read_text() if self.events_file.is_file() else ""
            self.result = {**self.result, "message": "503 Service Unavailable",
                           "settle": {"log": [{"ts": "T1", "kind": "model_retry", "detail": "1/3 after 10s: 503"}],
                                      "model_errors": 1}}
        return super().request(method, params, timeout=timeout)


def test_model_retry_written_live_once_and_error_cleared_on_submit(wf_root):
    """I-31: model_retry reaches the event log while the turn runs, not at settle, and only once.
    I-32: a turn that recovered and submitted has no error."""
    node = _setup(wf_root)
    rt = StreamingRuntime(submit={"agent": "executor", "status": "ok", "summary": "s"})
    rt.events_file = wf_root / "workspace/runs/_run/events.jsonl"
    res = PiDriver(wf_root, MODEL, runtime=rt).run_turn(_req(wf_root, node))
    assert '"model_retry"' in rt.log_at_stream
    log = rt.events_file.read_text()
    assert log.count('"model_retry"') == 1
    assert res.submit is not None and res.error == ""
    assert rt.handlers == []


def test_lost_reply_commit_recovered_after_idle_fence_without_redispatch(wf_root):
    node = _setup(wf_root)

    class LostReply(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            result = super().request(method, params, timeout=timeout)
            if method == "session.run_turn":
                raise RuntimeError("reply lost after submit committed")
            return result

    runtime = LostReply(submit={"tool": "send", "summary": "first"})
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    req = _req(wf_root, node)
    assert driver.run_turn(req).error
    recovered = driver.run_turn(req)
    assert recovered.submit["summary"] == "first"
    assert not recovered.error
    assert [m for m, _ in runtime.calls].count("session.run_turn") == 1
    assert [m for m, _ in runtime.calls].count("session.cancel") == 1
    assert not (wf_root / "workspace/runs/t-wf/n1/executor/submit.json").exists()


def test_failed_idle_fence_preserves_commit_and_does_not_retry(wf_root):
    node = _setup(wf_root)
    runtime = FakeRuntime(raise_on="session.cancel")
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    req = _req(wf_root, node)
    spec, target = driver.launch_spec(req)
    target.write_text('{"tool":"send","summary":"first"}')
    driver.live.add(spec.session_key)
    result = driver.run_turn(req)
    assert result.aborted and "did not settle" in result.error
    assert target.exists()
    assert [m for m, _ in runtime.calls] == ["session.cancel"]


def test_cancelled_inflight_segment_never_reuses_commit_slot(wf_root):
    node = _setup(wf_root)

    class Inflight(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            self.calls.append((method, params))
            assert method == "session.cancel"
            return {"cancelled": True, "was_active": True}

    runtime = Inflight()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    req = _req(wf_root, node)
    spec, target = driver.launch_spec(req)
    target.write_text('{"tool":"send","summary":"late"}')
    driver.live.add(spec.session_key)
    result = driver.run_turn(req)
    assert result.aborted and "retry suppressed" in result.error
    assert target.exists()
    assert len(runtime.calls) == 1


def _configured_max_turns(node) -> int:
    return node.agent("executor").max_turns


def test_connection_error_retries_then_submits(wf_root):
    """First RPC connection failure waits 10s and the next run_turn can submit."""
    node = _setup(wf_root)

    class Flaky(FakeRuntime):
        def __init__(self):
            super().__init__(submit={"status": "done", "summary": "s", "artifacts": ["out/p.md"]})
            self.turns = 0

        def request(self, method, params=None, *, timeout=0):
            if method == "session.run_turn":
                self.turns += 1
                if self.turns == 1:
                    self.calls.append((method, params or {}))
                    raise RuntimeError("Connection error.")
            return super().request(method, params, timeout=timeout)

    waits: list[int] = []
    runtime = Flaky()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    driver._sleep = waits.append
    result = driver.run_turn(_req(wf_root, node))
    assert waits == [10]
    assert runtime.turns == 2
    assert [m for m, _ in runtime.calls].count("session.run_turn") == 2
    assert result.submit["status"] == "done" and result.error == "" and not result.fatal
    created = next(p for m, p in runtime.calls if m == "session.create")
    settle = created["launch_spec"]["turn_context"]["settle"]
    assert settle["max_turns"] == _configured_max_turns(node)
    assert MODEL_RETRY_DELAYS_S == (10, 30, 60)
    assert settle["model_retry_delays_s"] == list(MODEL_RETRY_DELAYS_S)
    assert CONNECTION_RETRY_DELAYS_S == (10, 30)


def test_connection_error_exhausted_stays_nonfatal(wf_root):
    node = _setup(wf_root)

    class Always(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            if method == "session.run_turn":
                self.calls.append((method, params or {}))
                raise RuntimeError("Connection error.")
            return super().request(method, params, timeout=timeout)

    waits: list[int] = []
    runtime = Always()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    driver._sleep = waits.append
    result = driver.run_turn(_req(wf_root, node))
    assert waits == [10, 30]
    assert [m for m, _ in runtime.calls].count("session.run_turn") == 3
    assert "Connection error" in result.error and not result.fatal and not result.aborted


def test_connection_retry_skips_auth_timeout_and_503(wf_root):
    node = _setup(wf_root)
    assert is_connection_error("Connection error.")
    assert not is_connection_error("503 Service Unavailable")
    assert not is_connection_error("timed out")
    assert not is_connection_error("401 Unauthorized")
    for message, fatal in (("401 Unauthorized", True), ("timed out", False), ("503 Service Unavailable", False)):
        class Once(FakeRuntime):
            def request(self, method, params=None, *, timeout=0, message=message):
                if method == "session.run_turn":
                    self.calls.append((method, params or {}))
                    raise RuntimeError(message)
                return super().request(method, params, timeout=timeout)

        waits: list[int] = []
        runtime = Once()
        driver = PiDriver(wf_root, MODEL, runtime=runtime)
        driver._sleep = waits.append
        result = driver.run_turn(_req(wf_root, node))
        assert waits == []
        assert [m for m, _ in runtime.calls].count("session.run_turn") == 1
        assert message in result.error
        assert result.fatal is fatal


def test_connection_retry_aborts_when_cancel_is_still_active(wf_root):
    node = _setup(wf_root)

    class ActiveOnCancel(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            self.calls.append((method, params or {}))
            if method == "session.run_turn":
                raise RuntimeError("Connection error.")
            if method == "session.cancel":
                return {"cancelled": True, "was_active": True}
            return self.result

    waits: list[int] = []
    runtime = ActiveOnCancel()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    driver._sleep = waits.append
    result = driver.run_turn(_req(wf_root, node))
    assert waits == []
    assert result.aborted and "retry suppressed" in result.error
    assert [m for m, _ in runtime.calls].count("session.run_turn") == 1


def test_connection_error_after_submit_reads_file_without_second_prompt(wf_root):
    node = _setup(wf_root)

    class WriteThenDrop(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            result = super().request(method, params, timeout=timeout)
            if method == "session.run_turn":
                raise RuntimeError("Connection error.")
            return result

    waits: list[int] = []
    runtime = WriteThenDrop(submit={"status": "done", "summary": "kept", "artifacts": ["out/p.md"]})
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    driver._sleep = waits.append
    result = driver.run_turn(_req(wf_root, node))
    assert waits == []
    assert [m for m, _ in runtime.calls].count("session.run_turn") == 1
    assert result.submit["summary"] == "kept" and result.error == ""


def test_returned_provider_connection_error_does_not_use_rpc_retries(wf_root):
    """settle_guard already spent 10/30/60. A returned model_error must not add 10/30."""
    node = _setup(wf_root)
    runtime = FakeRuntime(result={
        "status": "error",
        "message": "Connection error.",
        "outcome": {"stop_reason": "error", "error_message": "Connection error."},
        "settle": {"abort_reason": "model_error", "nudges": 0, "model_errors": 3, "log": []},
    })
    waits: list[int] = []
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    driver._sleep = waits.append
    result = driver.run_turn(_req(wf_root, node, agent="reviewer"))
    assert waits == []
    assert [m for m, _ in runtime.calls].count("session.run_turn") == 1
    assert result.submit is None
    assert result.abort_reason == "model_error"
    assert result.error == "Connection error."
    assert not result.fatal
