"""Only an accepted send/deliver ends a turn; nudges / max_turns / timeout / rejections are logged and fail the node."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_node, load_workflow
from backend.workflow.node_graph import write_control_context
from backend.workflow.pi_driver import McpEnvError, PiDriver, check_mcp_env
from backend.workflow.runner import Runner, TurnRequest, TurnResult
from tests.t_workflow.conftest import make_spec, make_workflow
from tests.t_workflow.fake_driver import FakeDriver

PLAN = {"main_plan.yaml": "# 计划\n"}
MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


def _events(root):
    path = root / "workspace/runs/_run/events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _req(root, node, agent="writer"):
    storage = root / "workspace/tmp/pi-workflow/r1234567" / f"t-wf__{node.id}.{agent}"
    ctx = write_control_context(root, node, agent, 1, storage, workspace=root / "workspace")
    return TurnRequest(node=node, agent=agent, attempt=1, prompt="p", workspace=root / "workspace",
                       run_id="r1234567", session_key=f"t-wf/{node.id}.{agent}", resume=False,
                       extra={"system": "S", "control_context_path": str(ctx), "storage_dir": str(storage)})


@pytest.mark.parametrize("result,reason", [
    (TurnResult(submit=None, nudges=2), "no_submit"),
    (TurnResult(submit=None, aborted=True, abort_reason="max_turns"), "max_turns"),
    (TurnResult(submit=None, aborted=True, abort_reason="timeout"), "timeout"),
    (TurnResult(submit=None, aborted=True, abort_reason="too_many_rejections"), "too_many_rejections"),
])
def test_node_fails_without_accepted_handoff(wf_root, result, reason):
    make_workflow(wf_root, "t-wf", ["a"])
    wf, nodes = load_workflow(wf_root, "t-wf")
    d = FakeDriver(wf_root, {("a", "writer"): [result]})
    assert Runner(wf_root, wf, nodes, d).run(plans=PLAN) == "failed"
    st = json.loads((wf_root / "workspace/runs/t-wf/a/status.json").read_text(encoding="utf-8"))
    assert st["status"] == "failed" and st["reason"] == reason and st["workflow"] == "t-wf"
    end = [e for e in _events(wf_root) if e["kind"] == "node_end"][-1]
    assert end["reason"] == reason
    settled = [e for e in _events(wf_root) if e["kind"] == "turn_end"][-1]
    assert settled["submitted"] is False and settled["abort_reason"] == result.abort_reason
    assert [c[1] for c in d.calls] == ["orchestrator", "writer"]  # reviewer never runs


class Rt:
    def __init__(self, result, rejections=()):
        self.result, self.rejections, self.calls = result, rejections, []

    def request(self, method, params=None, *, timeout=0):
        self.calls.append((method, params or {}))
        if method == "session.run_turn":
            spec = next(p["launch_spec"] for m, p in reversed(self.calls) if "launch_spec" in p)
            rej = Path(spec["mcp_bindings"]["harness_control"]["env"]["WORKFLOW_REJECTIONS_FILE"])
            rej.parent.mkdir(parents=True, exist_ok=True)
            with rej.open("a", encoding="utf-8") as fh:
                for r in self.rejections:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        return self.result


def test_driver_passes_settle_policy_and_logs(wf_root):
    make_workflow(wf_root, "t-wf", {"a": {"slots": {"note_md": "a/p.md"}}})
    node = load_node(wf_root, "t-wf", "a")
    settle = {"submitted": False, "nudges": 2, "turns": 80, "abort_reason": "max_turns",
              "log": [{"ts": "t1", "kind": "nudge", "detail": "1"}, {"ts": "t2", "kind": "nudge", "detail": "2"},
                      {"ts": "t3", "kind": "abort", "detail": "max_turns"}]}
    rt = Rt({"status": "ok", "outcome": {"stop_reason": "aborted"}, "settle": settle},
            rejections=[{"at": "t0", "errors": ["files[0] 不存在：x"]}])
    res = PiDriver(wf_root, MODEL, runtime=rt).run_turn(_req(wf_root, node))
    assert res.submit is None and res.aborted and res.abort_reason == "max_turns" and res.nudges == 2
    spec = rt.calls[0][1]["launch_spec"]
    pol = spec["turn_context"]["settle"]
    assert pol["max_nudges"] == 2 and pol["max_turns"] == 30 and pol["timeout_min"] == 120
    assert pol["submit_file"].endswith("runs/t-wf/a/writer/submit.json") and pol["workflow"] == "t-wf"
    ctx = json.loads(Path(spec["mcp_bindings"]["harness_control"]["env"]["WORKFLOW_CONTROL_CONTEXT"]).read_text())
    assert ctx["protocol"] == 4 and ctx["own_slots"] == ["note_md"] and ctx["visible_tools"][0] == "send"
    assert ctx["slot_paths"]["note_md"].endswith("artifacts/a/p.md")
    kinds = [e["kind"] for e in _events(wf_root)]
    assert kinds.count("nudge") == 2 and "turn_aborted" in kinds and "submit_rejected" in kinds


def test_driver_max_rejections_policy_and_event(wf_root):
    make_workflow(wf_root, "t-wf", ["a"])
    node = load_node(wf_root, "t-wf", "a")
    settle = {"submitted": False, "nudges": 0, "turns": 7, "abort_reason": "too_many_rejections", "rejections": 5,
              "log": [{"ts": "t1", "kind": "rejected_retry", "detail": "rejections=1/5"},
                      {"ts": "t2", "kind": "abort", "detail": "too_many_rejections"}]}
    rt = Rt({"status": "ok", "outcome": {"stop_reason": "aborted"}, "settle": settle})
    res = PiDriver(wf_root, MODEL, runtime=rt).run_turn(_req(wf_root, node))
    assert res.abort_reason == "too_many_rejections" and res.nudges == 0
    pol = rt.calls[0][1]["launch_spec"]["turn_context"]["settle"]
    assert pol["max_rejections"] == 5 and pol["rejections_file"].endswith("runs/t-wf/a/writer/submit_rejections.jsonl")
    ev = [e for e in _events(wf_root) if e["kind"] == "too_many_rejections"]
    assert ev and ev[0]["rejections"] == 5
    assert any(e["kind"] == "rejected_retry" for e in _events(wf_root))


def test_max_rejections_is_configurable():
    from backend.workflow.config import AgentCfg

    assert AgentCfg(id="w", kind="worker").max_rejections == 5
    assert AgentCfg(id="w", kind="worker", max_rejections=2).max_rejections == 2
    with pytest.raises(ValueError):
        AgentCfg(id="w", kind="worker", max_rejections=0)


def test_mcp_env_has_no_pi_template_syntax(wf_root):
    """Regression I-30: "$schema"/"$id" must never reach MCP env values (pi resolves them as templates)."""
    pkg = make_spec(wf_root, "dollar", outputs={"bom_json": {"role": "authority", "schema": "template/s.json"}})
    (pkg / "template").mkdir()
    (pkg / "template/s.json").write_text(json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema",
                                                     "$id": "urn:x", "type": "object"}), encoding="utf-8")
    make_workflow(wf_root, "t-wf", {"b": {"spec": "dollar", "slots": {"bom_json": "b/bom.json"},
                                          "agents": {"orchestrator": {"kind": "orchestrator"},
                                                     "writer": {"kind": "worker", "writes": ["bom_json"]},
                                                     "reviewer": {"kind": "reviewer"}}}})
    node = load_node(wf_root, "t-wf", "b")
    spec, _ = PiDriver(wf_root, MODEL, runtime=Rt({"status": "ok"})).launch_spec(_req(wf_root, node))
    for name, binding in spec.mcp_bindings.items():
        for key, value in binding["env"].items():
            assert "$" not in value and not value.startswith("!"), (name, key)
    with pytest.raises(McpEnvError):
        check_mcp_env({"x": {"env": {"A": "a$b"}}})
    with pytest.raises(McpEnvError):
        check_mcp_env({"x": {"env": {"A": "!cmd"}}})


def test_model_retry_delays_env_override(monkeypatch):
    from backend.workflow.pi_driver import model_retry_delays_s
    monkeypatch.setenv("PI_MODEL_RETRY_DELAYS_S", "1,2")
    assert model_retry_delays_s() == [1, 2]
    monkeypatch.setenv("PI_MODEL_RETRY_DELAYS_S", "bad")
    assert model_retry_delays_s() == [10, 30, 60]


def test_template_vars_from_env_file(tmp_path, monkeypatch):
    from backend.workflow.config import ConfigError, template_vars
    monkeypatch.delenv("HARNESS_LANGUAGE", raising=False)
    monkeypatch.delenv("OPENLCA_PROJECT_CATEGORY", raising=False)
    env = tmp_path / ".env"
    env.write_text('HARNESS_LANGUAGE="English"\nOPENLCA_PROJECT_CATEGORY="202606-harness-agent-LCA"\n')
    assert template_vars(env)["language"] == "English"
    env.write_text('OPENLCA_PROJECT_CATEGORY="202606-harness-agent-LCA"\n')
    with pytest.raises(ConfigError):
        template_vars(env)
