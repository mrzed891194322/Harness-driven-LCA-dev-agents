"""P2: package inject aggregation and writer vs observer rendering (§3.4)."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from backend.workflow.config import Node, default_flow, load_agent_def, load_spec
from backend.workflow.inject import Injector

REPO = Path(__file__).resolve().parents[3]
PKG = "src/tests/fixtures/specs/pkg_workspace_ok"


def _node() -> Node:
    data = {
        "id": "pkg-inject",
        "agents": {
            "executor": {"agent": "executor"},
            "reviewer": {"agent": "reviewer"},
        },
        "produces": [
            {"path": "pkg/out-main.json", "spec": PKG, "output": "main"},
            {"path": "pkg/out-extra.json", "spec": PKG, "output": "extra"},
        ],
    }
    data["flow"] = default_flow(data["agents"])
    node = Node.model_validate(data)
    for key, tpl in (("executor", "executor"), ("reviewer", "reviewer")):
        node.agents[key]._definition = load_agent_def(REPO, tpl)
    return node


def test_one_deliverable_section_per_spec(tmp_path: Path):
    node = _node()
    specs = {PKG: load_spec(REPO, PKG)}
    ws = tmp_path / "ws"
    (ws / "artifacts").mkdir(parents=True)
    inj = Injector(REPO, workspace=ws)
    user = inj(node, "reviewer", 1, None, specs)
    assert user.count("<deliverable_pkg_workspace_ok>") == 1
    assert "out-main.json" in user or "pkg/out-main.json" in user


def test_writer_vs_observer_deliverable(tmp_path: Path):
    node = _node()
    specs = {PKG: load_spec(REPO, PKG)}
    ws = tmp_path / "ws"
    (ws / "artifacts").mkdir(parents=True)
    inj = Injector(REPO, workspace=ws)
    writer = inj(node, "executor", 1, None, specs)
    observer = inj(node, "reviewer", 1, None, specs)
    assert "交付说明见系统提示词" in writer
    assert "Write out-main.json" in observer or "Write" in observer


def test_package_spec_block_in_system_for_writer(tmp_path: Path):
    node = _node()
    specs = {PKG: load_spec(REPO, PKG)}
    inj = Injector(REPO, workspace=tmp_path)
    sys = inj.system(node, "executor", specs=specs)
    assert "<spec id=pkg_workspace_ok" in sys
    assert "out-main.json" in sys