from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_rules_layout():
    g = ROOT / "harness/rules/global"
    assert sorted(p.name for p in g.glob("*.yaml")) and not list(g.glob("*.md"))
    assert not (ROOT / "harness/rules/roles").exists()
    assert not (ROOT / "harness/rules/delivery/status.yaml").exists()


def test_skills_dir_removed():
    """D19: harness/tools/skills/ is gone; skills live inside tool packages."""
    assert not (ROOT / "harness/tools/skills").exists()


def test_category_constant():
    from backend.workflow.layout import OPENLCA_PROJECT_CATEGORY

    assert OPENLCA_PROJECT_CATEGORY == "202606-harness-agent-LCA"


def test_workflows_are_packages():
    """D15: harness/workflows/<id>/workflow.yaml + nodes/<node>/{node.yaml, agents/}; no v5 dirs left."""
    w = ROOT / "harness/workflows"
    assert {"full-lca", "revise-lca"} <= {p.parent.name for p in w.glob("*/workflow.yaml")}
    for old in ("orchestrations", "nodes", "agents", "flows"):
        assert not (w / old).exists(), old
    assert not list(w.glob("*.yaml"))
    for pkg in w.glob("*/workflow.yaml"):
        for node in (pkg.parent / "nodes").iterdir():
            assert (node / "node.yaml").is_file() and (node / "agents").is_dir()


def test_system_tool_server_renamed():
    """D20: harness_control replaces lca_harness."""
    assert (ROOT / "harness/tools/harness_control/harness.yaml").is_file()
    assert not (ROOT / "harness/tools/lca_harness").exists()
