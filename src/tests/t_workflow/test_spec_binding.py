"""P4: Node.spec_binding resolution and I6 (§5.6)."""
from __future__ import annotations

import pytest

from backend.workflow.config import ConfigError, load_node, load_workflow, load_spec
from tests.t_workflow.conftest import REPO, make_node, node_ref, wf_root


def test_explicit_template_bindings_resolve():
    _, nodes = load_workflow(REPO, "demo-swapped")
    node = nodes[0]
    assert node.spec_binding(REPO, "reviewer").id == "review-verdict"
    assert node.spec_binding(REPO, "executor").format == "legacy"


def test_writer_from_produces_binding():
    _, nodes = load_workflow(REPO, "demo-write")
    node = nodes[0]
    spec = node.spec_binding(REPO, "executor")
    assert spec.format == "legacy"


def test_all_workflow_agents_resolve_binding():
    from backend.workflow.config import list_workflows

    for wf in list_workflows(REPO):
        _, nodes = load_workflow(REPO, wf)
        for node in nodes:
            for agent in node.agents:
                bound = node.spec_binding(REPO, agent)
                assert bound.id


def test_i6_from_produces_non_writer(wf_root):
    make_node(
        wf_root,
        "bad-bind",
        produces=[{"spec": "harness/specs/paragraph.yaml", "path": "p/out.md"}],
        agents={
            "executor": "executor",
            "reviewer": {"agent": "reviewer", "spec": {"from": "produces"}},
        },
    )
    with pytest.raises(ConfigError, match="from_produces_non_writer"):
        load_node(wf_root, node_ref("bad-bind"))