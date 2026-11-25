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

@pytest.mark.parametrize(("agent", "package", "usage_id"), [
    ("orchestrator", "orchestrate", "primary-dispatch"),
    ("reviewer", "review-verdict", "verdict-delivery"),
    ("executor", "exec-handoff", "assistant-handoff"),
])
def test_role_spec_and_usage_without_specs_map(tmp_path, agent, package, usage_id):
    import json
    from backend.workflow.config import load_node

    node = load_node(REPO, "src/tests/fixtures/workflows/trio/harness/workflows/nodes/fixture-trio.yaml")
    if package == "exec-handoff":
        node.agents[agent].spec = f"harness/specs/{package}"
    injector = Injector(REPO, workspace=tmp_path)
    text = injector.system(node, agent)
    usage, = yaml.safe_load((REPO / "harness/specs" / package / "usage.yaml").read_text())
    assert f"<spec id={package} version=1.0.0 form=receipt>" in text
    assert f"# {usage['title']}\n" in text and "{{submit_tool}}" not in text
    report = injector.build_session_injection_report(node, agent, attempt=1, user_prompt="fixture")
    assert report["sections"]["system_prompt"]["content"] == text
    assert report["actual"]["spec_id"] == package
    assert f"spec:{package}/{usage_id}" in report["actual"]["loaded"]
    serialized = json.dumps(report)
    assert "package_hash" not in serialized and "rules_hash" not in serialized


def test_observer_usage_filters_audience_and_trims_items(tmp_path):
    node = _node()
    spec = load_spec(REPO, PKG)
    spec.usage_template = yaml.safe_dump([
        {"id": "private", "title": "bound only", "prompt": "writer only"},
        {"id": "observe", "title": "observer instructions", "audience": "observer",
         "prompt_items": [{"id": "keep", "text": "Inspect {{node_id}}"},
                          {"id": "drop", "text": "trimmed observer item"}]},
    ])
    node.rules_trim = {"observe": ["drop"]}
    injector = Injector(REPO, workspace=tmp_path)
    text = injector.system(node, "reviewer", {PKG: spec})
    assert text.count("# observer instructions\n- Inspect pkg-inject") == 1
    assert "writer only" not in text and "trimmed observer item" not in text
    node.rules_skip = ["spec:pkg_workspace_ok/observe"]
    assert "observer instructions" not in injector.system(node, "reviewer", {PKG: spec})


def test_shared_rule_emitted_once_and_conflict_rejected(tmp_path):
    import shutil
    from backend.workflow.config import ConfigError

    node = _node()
    spec = load_spec(REPO, PKG)
    shared = "rules/fixture/shared.yaml"
    duplicate = "rules/fixture/duplicate.yaml"
    spec.shared_rules = [shared]
    node.inject = [duplicate]
    shutil.copytree(REPO / "harness/rules/global", tmp_path / "harness/rules/global")
    folder = tmp_path / "harness/rules/fixture"
    folder.mkdir()
    data = {"id": "fixture-rule", "title": "shared rule", "prompt": "same text"}
    for rel in (shared, duplicate):
        (tmp_path / "harness" / rel).write_text(yaml.safe_dump(data))
    injector = Injector(tmp_path)
    text = injector.system(node, "executor", {PKG: spec})
    assert text.count("# shared rule\nsame text") == 1
    assert text.index("# shared rule") < text.index("</spec>")
    (tmp_path / "harness" / duplicate).write_text(yaml.safe_dump({**data, "prompt": "different text"}))
    with pytest.raises(ConfigError, match="conflicting rule text for fixture-rule"):
        injector.system(node, "executor", {PKG: spec})


@pytest.mark.parametrize(("agent", "package"), [("literature-searcher", "literature-search"), ("calculator", "calc-result")])
def test_bound_result_usage_without_produces_match(tmp_path, agent, package):
    from backend.workflow.config import load_node

    node = load_node(REPO, "src/tests/fixtures/workflows/ext/nodes/ext-node.yaml")
    text = Injector(REPO, tmp_path).system(node, agent)
    assert f"<spec id={package} version=0.1.0 form=results>" in text
    assert "# 中间结果交卷" in text and "{{submit_tool}}" not in text
