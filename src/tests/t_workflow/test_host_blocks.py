"""P1d: host block state machine (compatible inject unchanged)."""
from __future__ import annotations

import json
from pathlib import Path

from backend.workflow.config import load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.host_blocks import HostBlockStore, KIND_REWORK
from backend.workflow.inject import Injector
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.turn import TurnResult
from tests.t_workflow.conftest import make_node, node_ref, spec_ref

FIXTURE_RUN = Path(__file__).resolve().parents[1] / "fixtures/runs/a33ee31b0c0c49d88f56ef24255b0aa5"
BOM_APPROVE = FIXTURE_RUN / "submits/bom-reviewer-attempt_2-submit.json"
BOM_REJECT = FIXTURE_RUN / "submits/bom-reviewer-attempt_1-submit.json"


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


def test_reject_opens_rework_approve_closes(wf_root, monkeypatch):
    node = _trio(wf_root)
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    ws = wf_root / "workspace"
    inj = Injector(wf_root, workspace=ws)
    captured: list[dict] = []

    def builder(n, agent, attempt, feedback, specs_, context=None):
        prompt = inj(n, agent, attempt, feedback, specs_, context or {})
        captured.append({"agent": agent, "attempt": attempt, "feedback": feedback, "prompt": prompt})
        return prompt

    reject_raw = json.loads(BOM_REJECT.read_text(encoding="utf-8"))
    reject_payload = {k: reject_raw[k] for k in ("verdict", "issues") if k in reject_raw}
    issue_token = reject_payload["issues"][0]["problem"]

    class Script:
        def __init__(self):
            self.orch = iter(["assign_executor", "assign_reviewer", "assign_executor", "assign_reviewer", "done"])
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
                if verdict == "reject":
                    return TurnResult(submit=reject_payload)
                return TurnResult(submit={"verdict": "approve", "comment": "ok"})
            from backend.workflow import layout

            dest = layout.produce_target(ws, req.node, "summary/s.md")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("draft", encoding="utf-8")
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

    monkeypatch.setattr("backend.workflow.node_graph.review_claims_gate_errors", lambda *_a, **_k: [])
    ctx = NodeContext(
        workspace=ws,
        run_id="host-blocks-bom",
        driver=Script(),
        prompt_builder=builder,
        specs=specs,
        events=EventLog(ws),
        host_checks=lambda _n: [],
        retry_interval=0,
        repo_root=wf_root,
    )
    outcome = NodeGraph(node, ctx).run()
    assert outcome.kind == "passed"

    orch_done = next(c for c in reversed(captured) if c["agent"] == "orchestrator")
    assert "<rework>" not in orch_done["prompt"]
    assert issue_token not in orch_done["prompt"]
    assert orch_done["feedback"] is None

    fb_dir = ws / "runs" / node.run_key / "feedback"
    assert any(issue_token in p.read_text(encoding="utf-8") for p in fb_dir.glob("round_*.md"))


def test_host_block_store_roundtrip():
    store = HostBlockStore()
    store.open_rework(
        target_agent="executor",
        node_run_key="n1",
        source_agent="reviewer",
        feedback_path="/tmp/r1.md",
        round=1,
    )
    store.review.status = "rejected"
    blocks, review = store.to_state()
    back = HostBlockStore.from_state(blocks, review)
    assert len(back.blocks) == 1
    assert back.blocks[0].status == "open"
    back.close_rework_and_check_failures(by="reviewer", reason="approve")
    assert back.blocks[0].status == "closed"