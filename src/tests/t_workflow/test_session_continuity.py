"""The real graph/driver retain three histories through every kind of rework."""
from dataclasses import replace
from pathlib import Path

import pytest

from backend.workflow.config import load_node, load_spec
from backend.workflow.inject import Injector
from backend.workflow.events import EventLog
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.pi_driver import PiDriver
from tests.t_workflow.conftest import make_node, node_ref, spec_ref
from tests.t_workflow.test_pi_driver import FakeRuntime, MODEL, _req


def _trio(root):
    make_node(root, "n1", produces=[{"spec": spec_ref("paragraph"), "path": "out/p.md"}], agents={
        "orchestrator": "orchestrator",
        "executor": "executor",
        "reviewer": "reviewer",
    })
    return load_node(root, node_ref("n1"))


def test_three_sessions_survive_reject_host_checks_and_transport_retry(wf_root, monkeypatch):
    node = _trio(wf_root)
    art = wf_root / "workspace" / "artifacts" / "out" / "p.md"
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_text("offline paragraph", encoding="utf-8")

    class ScriptedRuntime(FakeRuntime):
        _ORCH = ("assign_executor", "assign_reviewer", "assign_executor", "assign_reviewer", "done")

        def __init__(self):
            super().__init__()
            self.transport_failed = False
            self._orch_n = 0
            self._review_n = 0

        def _orch_status(self) -> str:
            if self._orch_n < len(self._ORCH):
                status = self._ORCH[self._orch_n]
            elif (self._orch_n - len(self._ORCH)) % 2 == 0:
                status = "assign_reviewer"
            else:
                status = "done"
            self._orch_n += 1
            return status

        def _review_verdict(self) -> str:
            self._review_n += 1
            return "reject" if self._review_n == 1 else "approve"

        def request(self, method, params=None, *, timeout=0):
            if method == "session.run_turn":
                spec = next(p["launch_spec"] for _, p in reversed(self.calls)
                            if p.get("launch_spec", {}).get("session_key") == params["session_key"])
                role = spec["agent"]
                if role == "executor" and not self.transport_failed:
                    self.transport_failed = True
                    self.calls.append((method, params))
                    raise RuntimeError("temporary connection error")
                if role == "orchestrator":
                    self.submit = {"status": self._orch_status(), "summary": "dispatch"}
                    if self.submit["status"] == "done":
                        self.submit["artifacts"] = ["out/p.md"]
                elif role == "reviewer":
                    self.submit = {"verdict": self._review_verdict()}
                    if self.submit["verdict"] == "reject":
                        self.submit["issues"] = [{"where": "p", "problem": "missing evidence", "expected": "cite source"}]
                elif role == "executor":
                    self.submit = {"status": "done", "summary": "wrote", "artifacts": ["out/p.md"]}
                else:
                    self.submit = None
            return super().request(method, params, timeout=timeout)

    runtime = ScriptedRuntime()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    requests = []
    run_turn = driver.run_turn
    def capture(req):
        requests.append(req)
        return run_turn(req)
    driver.run_turn = capture
    gate_results = iter([["review gate failure"], [], []])

    def _gate_errors(*_a):
        try:
            return next(gate_results)
        except StopIteration:
            return []

    monkeypatch.setattr("backend.workflow.checks.review_claims_gate_errors", _gate_errors)
    host_results = iter([["host check failure"], []])

    def _host_checks(_n):
        try:
            return next(host_results)
        except StopIteration:
            return []
    ctx = NodeContext(workspace=wf_root / "workspace", run_id="continuity-run", driver=driver,
                      prompt_builder=Injector(wf_root, workspace=wf_root / "workspace"),
                      specs={spec_ref("paragraph"): load_spec(wf_root, spec_ref("paragraph"))},
                      events=EventLog(wf_root / "workspace"), host_checks=_host_checks,
                      retry_interval=0, repo_root=wf_root)
    outcome = NodeGraph(node, ctx).run()
    assert outcome.kind == "passed", outcome
    creates = [p["launch_spec"] for m, p in runtime.calls if m == "session.create"]
    assert len(creates) == 3
    assert {s["agent"] for s in creates} == {"orchestrator", "executor", "reviewer"}
    assert len({s["session_key"] for s in creates}) == 3
    assert not any(m == "session.release" for m, _ in runtime.calls)
    for role in node.agents:
        turns = [r for r in requests if r.agent == role]
        assert len({r.session_key for r in turns}) == 1
        assert all(r.resume for r in turns if r.attempt > 1)
    assert any("review gate failure" in r.prompt for r in requests if r.agent == "reviewer")
    assert any("host check failure" in r.prompt for r in requests if r.agent == "executor")
    orch_after_reject = [
        r.prompt for r in requests if r.agent == "orchestrator" and "missing evidence" in r.prompt
    ]
    assert orch_after_reject, "reject feedback should reach orchestrator during rework"
    orch_after_approve = [
        r.prompt for r in requests
        if r.agent == "orchestrator" and r.attempt > 1 and "missing evidence" not in r.prompt
    ]
    assert orch_after_approve, "approve should clear stale reject from orchestrator prompt"
    driver.release_all()
    assert {p["session_key"] for m, p in runtime.calls if m == "session.release"} == {s["session_key"] for s in creates}
    assert not driver.live


@pytest.mark.parametrize("role", ["orchestrator", "executor", "reviewer"])
def test_persisted_history_resumed_and_new_run_isolated(wf_root, role):
    node = _trio(wf_root)
    runtime = FakeRuntime()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    req = _req(wf_root, node, agent=role, rnd=2, resume=True)
    spec, _ = driver.launch_spec(req)
    history = Path(spec.session_storage["session_file"])
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text('{}\n')
    assert not driver.run_turn(req).error
    assert runtime.calls[0][0] == "session.resume"
    new_req = replace(req, run_id="run12345-different", attempt=1, resume=False)
    other, _ = driver.launch_spec(new_req)
    assert other.session_key != spec.session_key
    assert other.session_storage["session_file"] != str(history)
    assert not driver.run_turn(new_req).error
    assert [m for m, _ in runtime.calls].count("session.create") == 1


def test_each_accepted_dispatch_routes_once_and_approve_precedes_done(wf_root):
    node = _trio(wf_root)
    art = wf_root / "workspace" / "artifacts" / "out" / "p.md"
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_text("offline paragraph", encoding="utf-8")

    class DispatchRuntime(FakeRuntime):
        def __init__(self):
            super().__init__()
            self.roles = []
            self.dispatch = iter(["assign_executor", "assign_reviewer", "done"])

        def request(self, method, params=None, *, timeout=0):
            if method == "session.run_turn":
                spec = next(p["launch_spec"] for _, p in reversed(self.calls)
                            if p.get("launch_spec", {}).get("session_key") == params["session_key"])
                role = spec["agent"]
                self.roles.append(role)
                if role == "orchestrator":
                    self.submit = {"status": next(self.dispatch), "summary": "dispatch"}
                    if self.submit["status"] == "done":
                        self.submit["artifacts"] = ["out/p.md"]
                elif role == "executor":
                    self.submit = {"status": "done", "summary": "wrote", "artifacts": ["out/p.md"]}
                elif role == "reviewer":
                    self.submit = {"verdict": "approve"}
                else:
                    self.submit = None
            return super().request(method, params, timeout=timeout)

    runtime = DispatchRuntime()
    driver = PiDriver(wf_root, MODEL, runtime=runtime)
    ctx = NodeContext(workspace=wf_root / "workspace", run_id="dispatch-once", driver=driver,
                      prompt_builder=lambda *a: "continue",
                      specs={spec_ref("paragraph"): load_spec(wf_root, spec_ref("paragraph"))},
                      events=EventLog(wf_root / "workspace"), host_checks=lambda n: [], retry_interval=0,
                      repo_root=wf_root)
    assert NodeGraph(node, ctx).run().kind == "passed"
    assert runtime.roles == ["orchestrator", "executor", "orchestrator", "reviewer", "orchestrator"]
