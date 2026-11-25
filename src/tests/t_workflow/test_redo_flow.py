"""P5: redo_upstream submit shape for reviewer."""
from __future__ import annotations

from tests.t_workflow.fake_driver import FakeDriver, redo
from tests.t_workflow.conftest import make_node, node_ref, spec_ref, write_yaml
from backend.workflow.config import load_workflow
from backend.workflow.inject import Injector
from backend.workflow.runner import Runner


def test_reviewer_approve_redo_upstream_persisted(wf_root):
    make_node(wf_root, "c", requires=["b/b.md"], produces=[{"spec": spec_ref("summary"), "path": "c/c.md"}])
    make_node(wf_root, "b", produces=[{"spec": spec_ref("paragraph"), "path": "b/b.md"}])
    write_yaml(wf_root / "harness/workflows/orchestrations/redo.yaml", {"nodes": [node_ref("b"), node_ref("c")]})
    wf, nodes = load_workflow(wf_root, "redo")
    d = FakeDriver({("c", "executor"): [redo("b", "b/b.md")], ("c", "reviewer"): ["redo"]})
    r = Runner(wf_root, wf, nodes, d, prompt_builder=Injector(wf_root))
    assert r.run(plans={"main_plan.md": "# 计划"}) == "redo_upstream"