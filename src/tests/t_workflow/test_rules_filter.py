"""Node-level rules_skip and rules_trim filters (agent-level filters were dropped in v6)."""
from __future__ import annotations

from backend.workflow.config import load_node
from backend.workflow.inject import Injector
from tests.t_workflow.conftest import make_workflow


def test_rules_skip_whole_global_rule(wf_root):
    make_workflow(wf_root, "t-wf", {"skip-lang": {"rules_skip": ["rules/global/10-language.yaml"]}})
    node = load_node(wf_root, "t-wf", "skip-lang")
    for agent in node.all_agents:
        sys = Injector(wf_root).system(node, agent)
        assert "# 语言" not in sys and "一律使用" not in sys
        assert "# 红线" in sys


def test_rules_trim_items(wf_root):
    make_workflow(wf_root, "t-wf", {"trim-red": {
        "rules_trim": {"rules/global/00-redlines.yaml": ["openlca_scope", "network_sources"]}}})
    node = load_node(wf_root, "t-wf", "trim-red")
    sys = Injector(wf_root).system(node, "writer")
    assert "openLCA" not in sys
    assert "只按 `<plan>`" in sys
