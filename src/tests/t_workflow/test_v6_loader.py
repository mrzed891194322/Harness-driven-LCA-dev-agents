"""harness-arch-v6 §10.5: workflow package loader (D15, D17, D18, I9, D22 O7)."""
from __future__ import annotations

import shutil

import pytest
import yaml

from backend.workflow.config import ConfigError, list_workflows, load_workflow
from tests.t_workflow.conftest import REPO, install_stub_plugin, make_workflow, write_yaml


def _pkg(root, **kw):
    return make_workflow(root, "t-wf", ["a"], **kw)


def _edit(path, **changes):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for k, v in changes.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    write_yaml(path, data)


def _fails(root, match):
    with pytest.raises(ConfigError, match=match):
        load_workflow(root, "t-wf")


def test_minimal_package_loads(wf_root):
    _pkg(wf_root)
    wf, nodes = load_workflow(wf_root, "t-wf")
    node = nodes[0]
    assert wf.id == "t-wf" and node.workflow == "t-wf" and node.run_path == "t-wf/a"
    assert node.orchestrator == "orchestrator" and node.agents == ["writer", "reviewer"]
    assert node.kind("orchestrator") == "orchestrator" and node.is_writer("writer") and not node.is_writer("reviewer")
    assert list_workflows(wf_root) == ["t-wf"]


@pytest.mark.parametrize("key", ["orchestrator", "agents"])
def test_node_requires_orchestrator_and_agents(wf_root, key):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/node.yaml", **{key: None})
    _fails(wf_root, f"node.yaml:.*{key}")


def test_empty_agents_list(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/node.yaml", agents=[])
    _fails(wf_root, "agents")


def test_agent_reference_missing_file(wf_root):
    pkg = _pkg(wf_root)
    (pkg / "nodes/a/agents/reviewer.yaml").unlink()
    _fails(wf_root, "引用的 agent 文件不存在")


def test_agent_file_not_referenced(wf_root):
    pkg = _pkg(wf_root)
    write_yaml(pkg / "nodes/a/agents/extra.yaml", {"kind": "reviewer"})
    _fails(wf_root, "extra.yaml.*未被 node.yaml 引用")


def test_workflow_node_missing_or_unreferenced(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "workflow.yaml", nodes=["a", "ghost"])
    _fails(wf_root, "ghost")
    _edit(pkg / "workflow.yaml", nodes=["a"])
    shutil.copytree(pkg / "nodes/a", pkg / "nodes/b")
    _fails(wf_root, "节点目录未被 workflow.yaml 引用")


@pytest.mark.parametrize("file,key", [
    ("workflow.yaml", "produces"), ("workflow.yaml", "orchestrator"),
    ("nodes/a/node.yaml", "writes"), ("nodes/a/node.yaml", "tools"),
    ("nodes/a/node.yaml", "allow"), ("nodes/a/node.yaml", "access"), ("nodes/a/node.yaml", "prompt"),
    ("nodes/a/agents/orchestrator.yaml", "tools"), ("nodes/a/agents/orchestrator.yaml", "allow"),
    ("nodes/a/agents/orchestrator.yaml", "writes"), ("nodes/a/agents/writer.yaml", "bogus"),
])
def test_lower_level_or_unknown_keys_rejected(wf_root, file, key):
    pkg = _pkg(wf_root)
    _edit(pkg / file, **{key: ["x"]})
    _fails(wf_root, rf"{file.split('/')[-1]}:\d+.*{key}")


def test_orchestrator_slot_kind_mismatch(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/orchestrator.yaml", kind="worker")
    _fails(wf_root, "必须是 kind: orchestrator")


def test_agents_list_cannot_hold_orchestrator(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/node.yaml", agents=["writer", "reviewer", "orchestrator"])
    _fails(wf_root, "不得包含编排者")
    _edit(pkg / "nodes/a/node.yaml", agents=["writer", "reviewer", "boss"])
    write_yaml(pkg / "nodes/a/agents/boss.yaml", {"kind": "orchestrator"})
    _fails(wf_root, "不得引用 kind: orchestrator")


def test_id_must_match_file_and_dir(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/writer.yaml", id="author")
    _fails(wf_root, "必须等于文件名")
    _edit(pkg / "nodes/a/agents/writer.yaml", id="writer")
    _edit(pkg / "nodes/a/node.yaml", id="b")
    _fails(wf_root, "必须等于节点目录名")


def test_worker_writes_must_be_node_slots(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/writer.yaml", writes=["other"])
    _fails(wf_root, r"writer\.yaml:\d+.*不在本节点 produces\.slots")


def test_required_slot_must_be_covered_by_a_worker(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/writer.yaml", writes=[])
    _fails(wf_root, "没有被任何 worker 的 writes 覆盖")


def test_reviewer_cannot_write(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/reviewer.yaml", writes=["note_md"])
    _fails(wf_root, "reviewer 不得声明 writes")


def test_old_single_file_node_layout_rejected(wf_root):
    pkg = _pkg(wf_root)
    write_yaml(pkg / "nodes/legacy.yaml", {"id": "legacy"})
    _fails(wf_root, "旧 nodes/<node>.yaml 单文件布局已废弃")


def test_package_may_hold_only_known_entries(wf_root):
    pkg = _pkg(wf_root)
    (pkg / "README.md").write_text("x", encoding="utf-8")
    _fails(wf_root, "只允许 workflow.yaml 和 nodes/")


@pytest.mark.parametrize("agent_id", ["messages", "results", "_run", "status", "attempt_1", "host",
                                      "done", "failed", "blocked", "redo_upstream"])
def test_reserved_agent_ids(wf_root, agent_id):
    """D22 O7: ids that collide with runs/<wf>/<node>/ entries or terminal names."""
    agents = {"orchestrator": {"kind": "orchestrator"}, "writer": {"kind": "worker", "writes": ["note_md"]},
              agent_id: {"kind": "reviewer"}}
    make_workflow(wf_root, "t-wf", {"a": {"agents": agents}})
    _fails(wf_root, "保留名|agent id")


def test_tools_cannot_name_the_system_server(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/writer.yaml", tools=["harness_control"])
    _fails(wf_root, "系统工具 server")


def test_allow_must_name_a_bound_server_and_no_system_actions(wf_root):
    install_stub_plugin(wf_root, "stub", readonly=["ping"])
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/agents/writer.yaml", tools=["stub"], allow={"other": ["ping"]})
    _fails(wf_root, "allow.other")
    _edit(pkg / "nodes/a/agents/writer.yaml", tools=["stub"], allow={"stub": ["send"]})
    _fails(wf_root, "系统动作")


def test_slot_names_and_paths(wf_root):
    pkg = _pkg(wf_root)
    _edit(pkg / "nodes/a/node.yaml", produces={"spec": "t-note", "slots": {"note_md": "a/n.md", "zzz": "a/z.md"}})
    _fails(wf_root, "zzz")
    _edit(pkg / "nodes/a/node.yaml", produces={"spec": "t-note", "slots": {"note_md": "plan/n.md"}})
    _fails(wf_root, "槽位路径")


def test_may_redo_must_be_earlier_node(wf_root):
    make_workflow(wf_root, "t-wf", {"a": {}, "b": {"slots": {"note_md": "b/n.md"}, "redo": {"may_redo": ["b"]}}})
    _fails(wf_root, "may_redo")


def test_real_packages_load_and_same_node_ids_do_not_collide(revision_root):
    """O6: full-lca and revise-lca share node ids; run paths differ by workflow prefix."""
    _, full = load_workflow(revision_root, "full-lca")
    _, rev = load_workflow(revision_root, "revise-lca")
    assert [n.id for n in full] == [n.id for n in rev] == ["lca-bom", "lca-mapping", "lca-analysis", "lca-report"]
    assert [n.run_path for n in full] == ["full-lca/lca-bom", "full-lca/lca-mapping", "full-lca/lca-analysis", "full-lca/lca-report"]
    assert [n.run_path for n in rev] == ["revise-lca/lca-bom", "revise-lca/lca-mapping", "revise-lca/lca-analysis", "revise-lca/lca-report"]
    for node in full + rev:
        assert node.kind(node.orchestrator) == "orchestrator"
        assert node.agents_of("reviewer") and any(node.is_writer(a) for a in node.agents)


def test_harness_edit_templates_pass_the_loader(tmp_path):
    """§10.7.5 / D16: the harness-edit workflow template is a valid package as shipped (copied, renamed)."""
    tpl = REPO / ".agents/skills/harness-edit/templates/workflow-package"
    if not tpl.is_dir():
        pytest.skip("harness-edit templates not present")
    root = tmp_path / "proj"
    ignore = shutil.ignore_patterns("__pycache__")
    for rel in ("harness/rules", "harness/specs", "harness/knowledge"):
        shutil.copytree(REPO / rel, root / rel, ignore=ignore)
    (root / "harness/tools").symlink_to(REPO / "harness/tools", target_is_directory=True)
    shutil.copytree(tpl, root / "harness/workflows/my-workflow", ignore=ignore)
    wf, nodes = load_workflow(root, "my-workflow")
    assert nodes and all(n.kind(n.orchestrator) == "orchestrator" and n.agents for n in nodes)
