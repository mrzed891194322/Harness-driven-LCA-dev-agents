"""P5: submit archive path layout for host read (fake driver)."""
from __future__ import annotations

import json

from backend.workflow import layout
from backend.workflow.config import load_node
from backend.workflow.turn import TurnRequest
from tests.t_workflow.conftest import make_node, node_ref, spec_ref
from tests.t_workflow.fake_driver import FakeDriver


def test_submit_json_roundtrip(wf_root):
    make_node(wf_root, "n", produces=[{"spec": spec_ref("paragraph"), "path": "text/p.md"}])
    node = load_node(wf_root, node_ref("n"))
    ws = wf_root / "workspace"
    req = TurnRequest(
        node=node, agent="executor", attempt=2, prompt="", workspace=ws,
        run_id="t", session_key="n.executor", resume=True,
    )
    res = FakeDriver().run_turn(req)
    assert res.submit_path == layout.node_dir(ws, node.run_key) / "executor" / "attempt_2" / "submit.json"
    on_disk = json.loads(res.submit_path.read_text(encoding="utf-8"))
    assert on_disk["status"] == "done"