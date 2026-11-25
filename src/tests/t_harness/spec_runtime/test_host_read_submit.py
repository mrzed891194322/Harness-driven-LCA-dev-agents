"""P5 stub: NodeGraph._host_read_submit reads archived bytes (§3.8.4)."""
from __future__ import annotations

import json
from pathlib import Path

from backend.workflow.config import load_workflow
from backend.workflow.events import EventLog
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.turn import TurnRequest, TurnResult
from tests.t_workflow.conftest import REPO


def test_host_read_submit_from_memory_dict(tmp_path: Path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    _, nodes = load_workflow(REPO, "bom-extract-04")
    node = nodes[0]
    ctx = NodeContext(
        workspace=ws,
        run_id="host-read",
        driver=lambda _r: TurnResult(),
        prompt_builder=type("P", (), {"root": REPO})(),
        specs={},
        events=EventLog(ws),
        host_checks=lambda _n: [],
    )
    graph = NodeGraph(node, ctx)
    req = TurnRequest(
        node=node,
        agent="orchestrator",
        attempt=1,
        prompt="",
        workspace=ws,
        run_id="host-read",
        session_key=f"{node.run_key}.orchestrator",
        resume=False,
    )
    payload = {"status": "assign_executor", "summary": "go"}
    raw, sha = graph._host_read_submit(TurnResult(submit=payload), req)
    assert raw["status"] == "assign_executor"
    assert len(sha) == 64
    arch = ws / "runs" / node.run_key / "orchestrator" / "attempt_1" / "submit.json"
    assert arch.is_file()
    assert json.loads(arch.read_text(encoding="utf-8"))["summary"] == "go"