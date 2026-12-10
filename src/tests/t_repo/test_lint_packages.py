"""lint_workflow_packages / lint_tool_packages (harness-arch-v6 §10.6): repo clean, --root on staged packages."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
WF = REPO / "src/scripts/dev/lint_workflow_packages.py"
TOOLS = REPO / "src/scripts/dev/lint_tool_packages.py"


def run(script, *args):
    return subprocess.run([sys.executable, str(script), *args], cwd=REPO, capture_output=True, text=True)


def test_repo_packages_clean():
    for script in (WF, TOOLS):
        res = run(script)
        assert res.returncode == 0, res.stdout + res.stderr


def _stage_wf(tmp_path):
    pkg = tmp_path / "full-lca"
    shutil.copytree(REPO / "harness/workflows/full-lca", pkg, ignore=shutil.ignore_patterns("__pycache__"))
    return pkg


def test_staged_workflow_ok_then_layout_and_reserved_errors(tmp_path):
    pkg = _stage_wf(tmp_path)
    assert run(WF, "--root", str(pkg)).returncode == 0
    (pkg / "notes.md").write_text("x")
    res = run(WF, "--root", str(pkg))
    assert res.returncode == 1 and "只允许 workflow.yaml 和 nodes/" in res.stderr
    (pkg / "notes.md").unlink()
    node = next((pkg / "nodes").iterdir())
    data = yaml.safe_load((node / "node.yaml").read_text(encoding="utf-8"))
    victim = data["agents"][0]
    (node / "agents" / f"{victim}.yaml").rename(node / "agents/messages.yaml")
    data["agents"][0] = "messages"
    (node / "node.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    res = run(WF, "--root", str(pkg))
    assert res.returncode == 1 and "messages" in res.stderr


def test_staged_tool_package_rules(tmp_path):
    pkg = tmp_path / "my_tool"
    (pkg / ".claude-plugin").mkdir(parents=True)
    (pkg / ".claude-plugin/plugin.json").write_text(json.dumps({"name": "my-tool", "version": "0.1.0"}))
    (pkg / ".mcp.json").write_text(json.dumps({"mcpServers": {"my_tool": {"command": "python3", "args": ["x.py"]}}}))
    (pkg / "skills/my-tool").mkdir(parents=True)
    (pkg / "skills/my-tool/SKILL.md").write_text("---\nname: my-tool\ndescription: d\n---\n")
    hy = {"servers": {"my_tool": {"readonly_tools": ["a"], "write_tools": ["b"], "deny_tools": []}}}
    (pkg / "harness.yaml").write_text(yaml.safe_dump(hy))
    assert run(TOOLS, "--root", str(pkg)).returncode == 0
    hy["servers"]["my_tool"]["write_tools"] = ["a", "send"]
    hy["servers"]["other"] = {"readonly_tools": []}
    (pkg / "harness.yaml").write_text(yaml.safe_dump(hy))
    (pkg / "skills/my-tool/SKILL.md").write_text("---\nname: my-tool\n---\n")
    res = run(TOOLS, "--root", str(pkg))
    assert res.returncode == 1
    for needle in ("同时在", "系统动作", "servers.other", "description"):
        assert needle in res.stderr, (needle, res.stderr)
