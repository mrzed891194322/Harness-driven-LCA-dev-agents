"""approve 后编排器不应再注入已解决的 reject <rework>。"""

from __future__ import annotations

import json

from backend.workflow.config import load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.inject import Injector
from backend.workflow.layout import node_feedback_dir
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.turn import TurnResult
from tests.t_workflow.conftest import make_node, node_ref, spec_ref

ISSUE = "UNIQUE_REWORK_TOKEN_missing_citation"


def _trio(wf_root):
    make_node(
        wf_root,
        "orch",
        produces=[{"spec": spec_ref("summary"), "path": "summary/s.md"}],
        agents={
            "orchestrator": "orchestrator",
            "executor": "executor",
            "reviewer": "reviewer",
        },
    )
    return load_node(wf_root, node_ref("orch"))


def test_orchestrator_no_rework_when_feedback_cleared(wf_root):
    node = _trio(wf_root)
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    inj = Injector(wf_root)
    stale = "审核者送回：\n- 位置：x；问题：缺引用"
    with_rework = inj(node, "orchestrator", 2, stale, specs)
    assert "<rework>" in with_rework and "缺引用" in with_rework
    after_approve = inj(node, "orchestrator", 2, None, specs)
    assert "<rework>" not in after_approve
    assert "缺引用" not in after_approve


def test_node_graph_reject_rework_approve_done_omits_stale_rework(wf_root, monkeypatch):
    """Real node_graph: reject → executor rework → approve → orchestrator done."""
    node = _trio(wf_root)
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    ws = wf_root / "workspace"
    inj = Injector(wf_root, workspace=ws)
    captured: list[dict] = []

    def builder(n, agent, attempt, feedback, specs_, context=None):
        prompt = inj(n, agent, attempt, feedback, specs_, context or {})
        captured.append(
            {"agent": agent, "attempt": attempt, "feedback": feedback, "prompt": prompt}
        )
        return prompt

    class Script:
        def __init__(self):
            self.orch = iter(
                ["assign_executor", "assign_reviewer", "assign_executor", "assign_reviewer", "done"]
            )
            self.reviews = iter(["reject", "approve"])

        def run_turn(self, req):
            if req.agent == "orchestrator":
                status = next(self.orch)
                submit = {"status": status, "summary": "dispatch"}
                if status == "done":
                    submit["artifacts"] = ["summary/s.md"]
                return TurnResult(submit=submit)
            if req.agent == "reviewer":
                verdict = next(self.reviews)
                submit = {"verdict": verdict}
                if verdict == "reject":
                    submit["issues"] = [
                        {
                            "where": "s",
                            "problem": ISSUE,
                            "expected": "cite source",
                        }
                    ]
                return TurnResult(submit=submit)
            from backend.workflow import layout

            dest = layout.produce_target(ws, req.node, "summary/s.md")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("draft summary", encoding="utf-8")
            submit = {"status": "done", "summary": "wrote", "artifacts": ["summary/s.md"]}
            path = (
                layout.node_dir(ws, req.node.run_key)
                / req.agent
                / f"attempt_{req.attempt}"
                / "submit.json"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(submit, ensure_ascii=False), encoding="utf-8")
            return TurnResult(submit=submit, submit_path=path)

    monkeypatch.setattr(
        "backend.workflow.node_graph.review_claims_gate_errors", lambda *_a, **_k: []
    )
    ctx = NodeContext(
        workspace=ws,
        run_id="feedback-graph",
        driver=Script(),
        prompt_builder=builder,
        specs=specs,
        events=EventLog(ws),
        host_checks=lambda _n: [],
        retry_interval=0,
        repo_root=wf_root,
    )
    outcome = NodeGraph(node, ctx).run()
    assert outcome.kind == "passed", outcome

    rework_prompts = [
        c for c in captured if "<rework>" in c["prompt"] and ISSUE in c["prompt"]
    ]
    assert rework_prompts, "reject path must inject <rework> with the issue text"
    assert any(c["agent"] == "executor" for c in rework_prompts)
    assert any(c["agent"] == "orchestrator" for c in rework_prompts)

    orch = [c for c in captured if c["agent"] == "orchestrator"]
    assert orch, "orchestrator must be injected"
    done_prompt = orch[-1]["prompt"]
    assert "<rework>" not in done_prompt
    assert ISSUE not in done_prompt
    assert orch[-1]["feedback"] is None

    fb_dir = node_feedback_dir(ws, node.run_key, node.id)
    rounds = sorted(fb_dir.glob("round_*.md"))
    assert rounds, f"historical feedback files must remain under {fb_dir}"
    assert any(ISSUE in p.read_text(encoding="utf-8") for p in rounds)
    assert "host_feedback" in done_prompt
    assert any(p.name in done_prompt for p in rounds)