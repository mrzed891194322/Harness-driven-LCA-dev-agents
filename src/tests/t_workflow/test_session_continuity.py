"""Real NodeGraph + PiDriver: one pi session per agent survives rework, check failures and a transport retry."""
from pathlib import Path

import pytest

from backend.workflow.checks import product_gate
from backend.workflow.config import load_node
from backend.workflow.events import EventLog
from backend.workflow.inject import Injector
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.pi_driver import PiDriver
from tests.t_workflow.conftest import make_workflow
from tests.t_workflow.fake_driver import FakeDriver, _env
from tests.t_workflow.test_pi_driver import MODEL, FakeRuntime, _req


def _node(root):
    make_workflow(root, "t-wf", {"n1": {"slots": {"note_md": "out/p.md"}}})
    return load_node(root, "t-wf", "n1")


class ControlRuntime(FakeRuntime):
    """pi stand-in: each run_turn calls the real harness_control in-process with the session's MCP env."""

    def __init__(self, root, script=None, transport_fail_once=None):
        super().__init__()
        self.policy = FakeDriver(root, script)
        self.current = None
        self.roles: list[str] = []
        self.transport_fail_once = transport_fail_once

    def request(self, method, params=None, *, timeout=0):
        if method == "session.run_turn":
            req = self.current
            if req.agent == self.transport_fail_once:
                self.transport_fail_once = None
                self.calls.append((method, params or {}))
                raise RuntimeError("Connection error.")
            spec = next(p["launch_spec"] for _, p in reversed(self.calls)
                        if p.get("launch_spec", {}).get("session_key") == params["session_key"])
            env = spec["mcp_bindings"]["harness_control"]["env"]
            self.roles.append(req.agent)
            action = self.policy._action(req)
            kind = req.node.kind(req.agent)
            policy = {"orchestrator": self.policy._orchestrator, "worker": self.policy._worker,
                      "reviewer": self.policy._reviewer}[kind]
            tool, args = policy(req, action)
            from harness.tools.harness_control import main

            with _env(env):
                reply = getattr(main, tool)(args)
            assert reply.get("accepted"), reply
            self.calls.append((method, params or {}))
            return self.result
        return super().request(method, params, timeout=timeout)


class Driver(PiDriver):
    def run_turn(self, req):
        self.runtime.current = req
        return super().run_turn(req)


def _run(root, node, runtime):
    driver = Driver(root, MODEL, runtime=runtime)
    driver._sleep = lambda _s: None
    ws = root / "workspace"
    ctx = NodeContext(workspace=ws, run_id="cont1234", driver=driver, prompt_builder=Injector(root, ws),
                      events=EventLog(ws), gate=lambda n: product_gate(root, ws, n, {}), retry_interval=0,
                      repo_root=root)
    return driver, NodeGraph(node, ctx).run()


def test_three_sessions_survive_rework_check_failure_and_transport_retry(wf_root):
    node = _node(wf_root)
    # writer: first draft fails the product gate (BAD), rework after review; reviewer: rework once, then approve
    script = {("n1", "writer"): [("write", "BAD 初稿"), "auto", "auto"], ("n1", "reviewer"): ["approve", "rework", "approve"]}
    runtime = ControlRuntime(wf_root, script, transport_fail_once="writer")
    driver, out = _run(wf_root, node, runtime)
    assert out.kind == "passed", out
    creates = [p for m, p in runtime.calls if m in ("session.create", "session.resume")]
    keys = {p["launch_spec"]["session_key"] for p in creates}
    assert len(keys) == 3  # orchestrator, writer, reviewer: one session each
    assert [m for m, _ in runtime.calls].count("session.create") == 3
    roles = runtime.roles
    assert roles[0] == "orchestrator" and roles.count("reviewer") == 3
    events = [e["kind"] for e in EventLog(wf_root / "workspace").read()]
    assert "check_failed" in events
    driver.release_all()
    assert not driver.live


@pytest.mark.parametrize("role", ["orchestrator", "executor", "reviewer"])
def test_persisted_history_resumed_and_new_run_isolated(wf_root, role):
    from tests.t_workflow.test_pi_driver import _setup

    node = _setup(wf_root)
    runtime = FakeRuntime()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    req = _req(wf_root, node, agent=role, rnd=2, resume=True)
    spec, _ = driver.launch_spec(req)
    history = Path(spec.session_storage["session_file"])
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text('{}\n')
    assert not driver.run_turn(req).error
    assert runtime.calls[0][0] == "session.resume"
    new_req = _req(wf_root, node, agent=role, rnd=1, run_id="run12345-different")
    other, _ = driver.launch_spec(new_req)
    assert other.session_key != spec.session_key
    assert not driver.run_turn(new_req).error
    assert [m for m, _ in runtime.calls].count("session.create") == 1
