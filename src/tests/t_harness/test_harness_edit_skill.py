"""harness-edit skill (harness-arch-v6 §10.7.8): templates pass lints + loader, orchestrator file stays prompt-free,
no orchestrator-prompt question, checklist fields match the loader key sets, save gate, skill links."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from backend.workflow.config import (
    NODE_KEYS,
    SUBAGENT_KEYS,
    WORKFLOW_KEYS,
    Budget,
    load_workflow,
)

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / ".agents/skills/harness-edit"
TPL = SKILL / "templates"
WF_LINT = REPO / "src/scripts/dev/lint_workflow_packages.py"
TOOL_LINT = REPO / "src/scripts/dev/lint_tool_packages.py"


def lint(script, root):
    return subprocess.run([sys.executable, str(script), "--root", str(root)], cwd=REPO, capture_output=True, text=True)


def _stage(tmp_path, kind, pkg_id):
    dst = tmp_path / ".local/harness-edit-staging" / kind / pkg_id
    shutil.copytree(TPL / ("workflow-package" if kind == "workflow" else "tool-package"), dst)
    return dst


def test_workflow_template_is_complete_and_valid(tmp_path):
    stage = _stage(tmp_path, "workflow", "my-workflow")
    files = sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())
    assert files == ["nodes/node-id/agents/orchestrator.yaml", "nodes/node-id/agents/worker.yaml",
                     "nodes/node-id/node.yaml", "workflow.yaml"]
    node = yaml.safe_load((stage / "nodes/node-id/node.yaml").read_text(encoding="utf-8"))
    assert node["orchestrator"] == "orchestrator" and node["agents"] == ["worker"]
    res = lint(WF_LINT, stage)
    assert res.returncode == 0, res.stdout + res.stderr
    # loader parse inside a project copy
    proj = tmp_path / "proj"
    for sub in ("rules", "specs", "knowledge"):
        shutil.copytree(REPO / "harness" / sub, proj / "harness" / sub, ignore=shutil.ignore_patterns("__pycache__"))
    (proj / "harness/tools").symlink_to(REPO / "harness/tools", target_is_directory=True)
    shutil.copytree(stage, proj / "harness/workflows/my-workflow")
    _, nodes = load_workflow(proj, "my-workflow")
    assert nodes[0].kind(nodes[0].orchestrator) == "orchestrator" and nodes[0].agents == ["worker"]


def test_reviewer_spare_file_adds_cleanly(tmp_path):
    stage = _stage(tmp_path, "workflow", "my-workflow")
    shutil.copyfile(TPL / "reviewer-agent/reviewer.yaml", stage / "nodes/node-id/agents/reviewer.yaml")
    path = stage / "nodes/node-id/node.yaml"
    node = yaml.safe_load(path.read_text(encoding="utf-8"))
    node["agents"].append("reviewer")
    path.write_text(yaml.safe_dump(node, allow_unicode=True), encoding="utf-8")
    assert lint(WF_LINT, stage).returncode == 0


def test_tool_template_is_complete_and_valid(tmp_path):
    stage = _stage(tmp_path, "tool", "tool_name")
    for rel in (".claude-plugin/plugin.json", ".mcp.json", "skills/tool-name/SKILL.md", "harness.yaml", "README.md"):
        assert (stage / rel).is_file(), rel
    res = lint(TOOL_LINT, stage)
    assert res.returncode == 0, res.stdout + res.stderr


def test_orchestrator_template_has_no_prompt():
    data = yaml.safe_load((TPL / "workflow-package/nodes/node-id/agents/orchestrator.yaml").read_text(encoding="utf-8"))
    assert data == {"id": "orchestrator", "kind": "orchestrator"}


def _rows(name):
    text = (SKILL / "references" / name).read_text(encoding="utf-8")
    return [line.split("|") for line in text.splitlines() if re.match(r"^\| \d+ \| [WT]\d+ \|", line)]


def test_checklists_have_no_orchestrator_prompt_question():
    for name in ("interview-workflow.md", "interview-tools.md"):
        for cells in _rows(name):
            question = cells[3]
            assert not ("编排者" in question and "提示词" in question), cells[2]
    ids = [c[2].strip() for c in _rows("interview-workflow.md")]
    assert ids == [f"W{i}" for i in range(13)]


def test_checklist_field_names_exist_in_loader_key_sets():
    known = WORKFLOW_KEYS | NODE_KEYS | SUBAGENT_KEYS | set(Budget.model_fields) | {
        "spec", "slots", "may_redo", "worker", "reviewer", "orchestrator", "plan_file", "next", "zero", "failed",
        "blocked"}
    for cells in _rows("interview-workflow.md"):
        for token in re.findall(r"`([a-z_]+)`", cells[3]):
            assert token in known, (cells[2], token)


def _save(stage: Path, official: Path) -> bool:
    """The skill's gate: copy to the official location only when the staged package passes the lint."""
    if lint(WF_LINT, stage).returncode != 0:
        return False
    shutil.copytree(stage, official)
    return True


def test_save_gate_keeps_official_location_clean(tmp_path):
    stage = _stage(tmp_path, "workflow", "my-workflow")
    official = tmp_path / "harness/workflows/my-workflow"
    node = stage / "nodes/node-id/node.yaml"
    data = yaml.safe_load(node.read_text(encoding="utf-8"))
    data["writes"] = ["bom_json"]  # node-level permission: rejected (D18)
    node.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert _save(stage, official) is False and not official.exists()
    del data["writes"]
    node.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert _save(stage, official) is True and (official / "workflow.yaml").is_file()


def test_skill_links_exist():
    sys.path.insert(0, str(REPO / "src/scripts"))
    import doctor

    assert doctor.skill_links(REPO) == []


@pytest.mark.parametrize("doc", ["SKILL.md", "references/workflow.md", "references/tools.md"])
def test_no_v5_vocabulary(doc):
    text = (SKILL / doc).read_text(encoding="utf-8")
    for word in ("三件套", "orchestrations/", "tools.plugins", "mcp_allow", "lca_harness", "results 助手"):
        assert word not in text, word
    assert not re.search(r"(?<!work)flows/", text)
