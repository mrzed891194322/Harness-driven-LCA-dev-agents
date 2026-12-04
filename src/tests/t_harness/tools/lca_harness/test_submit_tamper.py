import asyncio
import json
from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.pi_driver import PiDriver
from backend.workflow.submit_archive import archive_submit
from backend.workflow.turn import TurnRequest, TurnResult
from backend.workflow.work_record import build_work_record
from tests.t_harness.tools.lca_harness.test_matrix import TRIO, project
from tests.t_workflow.fake_driver import FakeDriver
from tests.t_workflow.test_pi_driver import FakeRuntime


def test_memory_driver_under_lca_harness_switch(project):
    node = load_node(project, TRIO)
    ws = project / "workspace"
    payload = {"status": "assign_executor", "task": {"goal": "write draft"}}
    driver = FakeDriver({(node.id, "orchestrator"): [lambda req: TurnResult(submit=payload)]})
    specs = {p.spec: load_spec(project, p.spec) for p in node.produces}
    graph = NodeGraph(node, NodeContext(ws, "offline", driver, lambda *_: "fixture", specs,
                                        EventLog(ws), lambda _: [], repo_root=project))
    turn = graph._agent_fn("orchestrator")({})
    assert turn["next"] == "executor" and turn["last"]["orchestrator"] == payload
    assert not driver.reqs[0].extra.get("lca_harness_bound")


def test_non_recovered_retry_clears_first_acceptance(project, monkeypatch):
    from harness.tools.mcp.lca_harness.main import submit
    from harness.tools.shared.spec_runtime.submit_tool import accepted_record

    node = load_node(project, TRIO)
    req = TurnRequest(node, "orchestrator", 1, "offline", project / "workspace", "retry", "orch", False)
    goals = iter(["first draft", "retry draft"])

    class Interrupted(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            if method == "session.create":
                self.env = params["launch_spec"]["mcp_bindings"]["lca_harness"]["env"]
            if method == "session.run_turn":
                for key, value in self.env.items():
                    monkeypatch.setenv(key, value)
                record = accepted_record(Path(self.env["WORKFLOW_SPEC_BINDING_FILE"]), req.attempt)
                assert not record.exists()
                goal = next(goals)
                assert submit({"status": "assign_executor", "task": {"goal": goal}})["accepted"]
                assert json.loads(record.read_text())["task"]["goal"] == goal
                if goal == "first draft":
                    Path(self.env["WORKFLOW_SUBMIT_FILE"]).unlink()
                    raise RuntimeError("Connection error.")
            return super().request(method, params, timeout=timeout)

    driver = PiDriver(project, ModelProfile("p", "offline", "m"), runtime=Interrupted())
    waits = []
    driver._sleep = waits.append
    result = driver.run_turn(req)
    assert waits and not result.error and req.extra["lca_harness_bound"]
    assert result.submit["task"]["goal"] == "retry draft"
    assert result.submit["agent"] == "orchestrator"
    assert result.submit["spec_version"] == node.spec_binding(project, req.agent).version


async def exchange(binding, live):
    proc = await asyncio.create_subprocess_exec(
        binding["command"], *binding["args"], env=binding["env"], stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    seq = 0

    async def request(method, params, *, notify=False):
        nonlocal seq
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            seq += 1
            msg["id"] = seq
        proc.stdin.write(json.dumps(msg).encode() + b"\n")
        await proc.stdin.drain()
        if not notify:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=15)
            assert line, f"closed during {method}"
            response = json.loads(line)
            assert response.get("id") == seq and "error" not in response, response
            return response["result"]

    async def call(name, args):
        result = await request("tools/call", {"name": name, "arguments": args})
        return json.loads(result["content"][0]["text"])

    try:
        await request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                     "clientInfo": {"name": "offline", "version": "1"}})
        await request("notifications/initialized", {}, notify=True)
        tools = await request("tools/list", {})
        assert {t["name"] for t in tools["tools"]} == {"spec_inspect", "spec_validate", "submit"}
        inspected = await call("spec_inspect", {})
        assert {"package_hash", "rules_hash"}.isdisjoint(inspected["spec"])
        route = "assign_executor"
        payload = {"status": route, "task": {"goal": "write draft"}}
        rejections = Path(binding["env"]["WORKFLOW_REJECTIONS_FILE"])
        assert not (await call("spec_validate", {"payload": dict(payload, undeclared=None)}))["ok"]
        assert (await call("spec_validate", {"payload": payload}))["ok"]
        assert not live.exists() and not rejections.exists()
        rejected = await call("submit", dict(payload, undeclared=None))
        assert not rejected["accepted"]
        record = json.loads(rejections.read_text())
        assert record["agent"] == "orchestrator" and record["spec_id"] == "orchestrate"
        assert record["outcome"] == route and record["codes"]
        assert (await call("submit", payload))["accepted"]
        saved = live.read_bytes()
        assert (await call("submit", payload))["already_submitted"]
        assert live.read_bytes() == saved
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            proc.kill()
            await proc.wait()


@pytest.mark.parametrize("case", ["accepted", "bad_field", "undeclared", "invalid_json", "empty",
                                  "binding", "valid_field"])
def test_archived_submit_host_recheck(project, case):
    node = load_node(project, TRIO)
    ws = project / "workspace"
    specs = {p.spec: load_spec(project, p.spec) for p in node.produces}
    launcher = PiDriver(project, ModelProfile("p", "offline", "m"), runtime=object())

    class Driver:
        def run_turn(self, req):
            spec, live = launcher.launch_spec(req)
            binding = spec.mcp_bindings["lca_harness"]
            asyncio.run(exchange(binding, live))
            arch = archive_submit(live.parent, req.attempt, {}, live=live)
            entry = json.loads(arch.read_text())
            if case in ("bad_field", "valid_field", "undeclared"):
                if case == "undeclared":
                    entry["undeclared"] = None
                else:
                    entry["task"]["goal"] = "" if case == "bad_field" else "review draft"
                arch.write_text(json.dumps(entry))
            elif case in ("invalid_json", "empty"):
                arch.write_text("{" if case == "invalid_json" else "")
            elif case == "binding":
                path = Path(binding["env"]["WORKFLOW_SPEC_BINDING_FILE"])
                doc = json.loads(path.read_text())
                doc["binding_hash"] = "changed"
                path.write_text(json.dumps(doc))
            return TurnResult(submit_path=arch)

    events = EventLog(ws)
    graph = NodeGraph(node, NodeContext(ws, "offline", Driver(), lambda *_: "fixture", specs, events,
                                        lambda _: [], repo_root=project))
    result = graph._agent_fn("orchestrator")({})
    recorded = build_work_record(ws)["steps"]
    if case == "accepted":
        assert result["next"] == "executor"
        assert any(s["kind"] == "submit" and s["outcome"] == "assign_executor" and "gate_digest" in s
                   for s in recorded)
    else:
        assert not any(s["kind"] == "submit" for s in recorded)
        assert any(r["kind"] == "submit_rejected" and r["by"] == "host" for r in events.read())
        if case == "binding":
            assert result["outcome"]["code"] == "binding_drift"


@pytest.mark.parametrize("updated,accepted", [("updated text", True), ("", False)])
def test_artifact_gate_drift(project, monkeypatch, updated, accepted):
    import yaml
    from harness.tools.mcp.lca_harness.main import submit

    ref = "harness/workflows/nodes/thin.yaml"
    output = "text/p.md"
    (project / ref).write_text(yaml.safe_dump({
        "id": "thin", "produces": [{"spec": "harness/specs/paragraph.yaml", "path": output}],
        "agents": {"executor": "executor"},
    }))
    node = load_node(project, ref)
    ws = project / "workspace"
    target = ws / "artifacts" / output
    target.parent.mkdir(parents=True)
    target.write_text("initial text")
    launcher = PiDriver(project, ModelProfile("p", "offline", "m"), runtime=object())

    class Driver:
        def run_turn(self, req):
            spec, live = launcher.launch_spec(req)
            for k, v in spec.mcp_bindings["lca_harness"]["env"].items():
                monkeypatch.setenv(k, v)
            assert submit({"status": "done", "summary": "finished", "artifacts": [output]})["accepted"]
            arch = archive_submit(live.parent, 1, {}, live=live)
            target.write_text(updated)
            return TurnResult(submit_path=arch)

    events = EventLog(ws)
    graph = NodeGraph(node, NodeContext(ws, "offline", Driver(), lambda *_: "fixture",
                                        {p.spec: load_spec(project, p.spec) for p in node.produces},
                                        events, lambda _: [], repo_root=project))
    graph._agent_fn("executor")({})
    steps = build_work_record(ws)["steps"]
    drift, = [r for r in steps if r["kind"] == "gate_drift"]
    assert drift["tool_gate_digest"] and drift["gate_digest"] == drift["outputs_digest"]
    assert drift["tool_gate_digest"] != drift["gate_digest"]
    assert any(r["kind"] == "submit" for r in steps) == accepted
    assert any(r["kind"] == "submit_rejected" for r in steps) != accepted


def test_mcp_submit_drops_field_outside_outcome_without_rejection(project, monkeypatch):
    """T1-04 fix: extra known field → accepted with warn, not archived, not logged as a rejection."""
    from harness.tools.mcp.lca_harness.main import submit
    from harness.tools.shared.spec_runtime.submit_tool import accepted_record

    node = load_node(project, TRIO)
    req = TurnRequest(node, "orchestrator", 1, "offline", project / "workspace", "drop", "orch", False)
    seen = {}

    class Capture(FakeRuntime):
        def request(self, method, params=None, *, timeout=0):
            if method == "session.create":
                self.env = params["launch_spec"]["mcp_bindings"]["lca_harness"]["env"]
            if method == "session.run_turn":
                for key, value in self.env.items():
                    monkeypatch.setenv(key, value)
                out = submit({"status": "assign_executor", "task": {"goal": "g"},
                              "artifacts": ["bom/bom.json"], "target_node": "x"})
                seen["out"] = out
                seen["record"] = json.loads(
                    accepted_record(Path(self.env["WORKFLOW_SPEC_BINDING_FILE"]), req.attempt).read_text())
                seen["rejections"] = Path(self.env["WORKFLOW_REJECTIONS_FILE"])
            return super().request(method, params, timeout=timeout)

    driver = PiDriver(project, ModelProfile("p", "offline", "m"), runtime=Capture())
    result = driver.run_turn(req)
    out = seen["out"]
    assert out["accepted"] is True
    dropped = sorted(w["msg"].split(":", 1)[0] for w in out["warnings"] if w["code"] == "outcome_field_dropped")
    assert dropped == ["artifacts", "target_node"]
    assert all(w["severity"] == "warn" for w in out["warnings"])
    assert "artifacts" not in seen["record"] and "target_node" not in seen["record"]
    assert not seen["rejections"].exists() or not seen["rejections"].read_text().strip()
    assert not result.error and "artifacts" not in result.submit
