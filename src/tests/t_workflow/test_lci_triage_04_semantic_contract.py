"""Offline contract tests for T2-04 triage semantics (skills/rules text + assistant turn budget)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.workflow import layout
from backend.workflow.config import load_node, load_rule, load_workflow
from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.pi_driver import PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")

FLOW_SKILL = REPO / "harness/tools/skills/lci-triage-flow-04/SKILL.md"
REVIEW_SKILL = REPO / "harness/tools/skills/lci-triage-review/SKILL.md"
AGENTIC_RULE = "rules/lca/pcfbench-triage-agentic.yaml"


def _skill_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "needle",
    [
        "替代选择",
        "共同组成",
        "未知配方",
        "explicit_cover",
        "找不齐可映射拆分路径",
    ],
)
def test_executor_skill_covers_composition_and_evidence(needle: str) -> None:
    text = _skill_text(FLOW_SKILL)
    assert needle in text


def test_executor_skill_or_not_and() -> None:
    text = _skill_text(FLOW_SKILL)
    assert "不要把未选分支" in text
    assert "or / 任选" in text
    assert "and / 混合物" in text


@pytest.mark.parametrize(
    "needle",
    [
        "分解未闭合",
        "机械",
        "替代选择",
        "explicit_cover",
        "勿遍历仓库",
    ],
)
def test_reviewer_skill_blocks_decompose_to_true_and_mechanical_flip(needle: str) -> None:
    text = _skill_text(REVIEW_SKILL)
    assert needle in text


def test_agentic_rule_alternative_vs_joint_composition() -> None:
    prompt = load_rule(REPO, AGENTIC_RULE).prompt
    assert "Alternative choices" in prompt
    assert "Joint composition" in prompt
    assert "Unknown formulation" in prompt
    assert "Failing to find a decomposable mapping path" in prompt


def test_lci_triage_04_assistant_settle_includes_deliverable_paths(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    _, nodes = load_workflow(REPO, "lci-triage-04")
    node = nodes[0]
    driver = PiDriver(REPO, MODEL, credentials_dir=tmp_path / "creds")
    req = TurnRequest(
        run_id="r1",
        session_key="s1",
        node=node,
        agent="executor",
        attempt=1,
        workspace=ws,
        prompt="u",
        resume=False,
        extra={"system": "sys"},
    )
    spec, _ = driver.launch_spec(req)
    settle = spec.turn_context["settle"]
    assert settle["require_submit"] is False
    triage = str(layout.produce_target(ws, node, node.produces[0].path))
    checklist = str(layout.node_dir(ws, node.run_key) / "executor" / "checklist.json")
    assert triage in settle["deliverable_files"]
    assert checklist in settle["deliverable_files"]
