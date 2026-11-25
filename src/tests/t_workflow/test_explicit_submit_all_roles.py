"""P5: every role gets submit tool + persisted submit.json in FakeDriver."""
from __future__ import annotations

from backend.workflow.config import load_node, load_spec
from backend.workflow.inject import Injector
from backend.workflow.turn import TurnRequest
from tests.t_workflow.conftest import REPO, make_node, node_ref, spec_ref
from tests.t_workflow.fake_driver import FakeDriver


def _trio_node(wf_root):
    make_node(
        wf_root,
        "all",
        produces=[{"spec": spec_ref("paragraph"), "path": "text/p.md"}],
        agents={
            "orchestrator": "orchestrator",
            "executor": {"prompt": "写文件并 submit。", "access": {"write": {"produces": True}}},
            "reviewer": "reviewer",
        },
    )
    return load_node(wf_root, node_ref("all"))


def test_inject_finish_mentions_submit_for_assistant(wf_root):
    node = _trio_node(wf_root)
    specs = {spec_ref("paragraph"): load_spec(wf_root, spec_ref("paragraph"))}
    sys = Injector(wf_root).system(node, "executor", specs=specs)
    assert "mcp__harness_work__submit" in sys
    assert "无交卷" not in sys


def test_fake_driver_writes_submit_path_for_each_role(wf_root):
    node = _trio_node(wf_root)
    ws = wf_root / "workspace"
    d = FakeDriver()
    for agent in ("orchestrator", "executor", "reviewer"):
        req = TurnRequest(
            node=node,
            agent=agent,
            attempt=1,
            prompt="",
            workspace=ws,
            run_id="ut",
            session_key=f"{node.id}.{agent}",
            resume=False,
        )
        res = d.run_turn(req)
        assert res.submit is not None, agent
        assert res.submit_path is not None and res.submit_path.is_file(), agent