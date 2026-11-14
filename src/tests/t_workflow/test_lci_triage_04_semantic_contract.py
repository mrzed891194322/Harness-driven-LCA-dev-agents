"""Offline contract for T2-04 semantics and scoped assistant turn budget (not model accuracy)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_rule, load_workflow
from backend.workflow.inject import Injector
from backend.workflow.pi_driver import PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")

FLOW_SKILL = REPO / "harness/tools/skills/lci-triage-flow-04/SKILL.md"
REVIEW_SKILL = REPO / "harness/tools/skills/lci-triage-review/SKILL.md"
AGENTIC_RULE = "rules/lca/pcfbench-triage-agentic.yaml"
MAPPING_RULE = "rules/lca/pcfbench-mapping-agentic.yaml"

# Synthetic MARKET snippets for prompt-contract documentation only (no host classifier).
SYNTHETIC_PAIRS = {
    "alternative": ("NaCl or SXS (either)", "替代选择"),
    "joint": ("component A and component B (both required)", "共同组成"),
    "unknown": ("proprietary blend, composition undisclosed", "未知配方"),
}


def _skill_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", SYNTHETIC_PAIRS)
def test_executor_skill_documents_synthetic_composition_pairs(kind: str) -> None:
    """Documents or/and/unknown via paired examples in the skill — does not prove model understanding."""
    snippet, label = SYNTHETIC_PAIRS[kind]
    text = _skill_text(FLOW_SKILL)
    assert snippet in text
    assert label in text


def test_composition_semantics_live_in_t2_04_skills_not_shared_agentic_rule() -> None:
    rule = load_rule(REPO, AGENTIC_RULE).prompt
    mapping = load_rule(REPO, MAPPING_RULE).prompt
    skill = _skill_text(FLOW_SKILL)
    assert "Alternative choices" not in rule
    assert "替代选择" in skill
    assert "共同组成" in skill
    assert "Joint composition" not in mapping


@pytest.mark.parametrize(
    "needle",
    [
        "explicit_cover",
        "not_mentioned",
        "找不齐可映射拆分路径",
        "product_information",
    ],
)
def test_executor_skill_incomplete_evidence_and_decompose(needle: str) -> None:
    assert needle in _skill_text(FLOW_SKILL)


@pytest.mark.parametrize(
    "needle",
    [
        "分解未闭合",
        "机械",
        "explicit_cover",
        "机械 approve",
        "机械因审核",
    ],
)
def test_reviewer_skill_evidence_and_no_mechanical_flip(needle: str) -> None:
    assert needle in _skill_text(REVIEW_SKILL)


def test_triage_04_audit_trace_covered_by_copy_result_tree_tests() -> None:
    """checklist.json promotion is integration-tested in test_run_batch_copy_artifacts."""
    path = REPO / "src/tests/t_benchmark/test_run_batch_copy_artifacts.py"
    text = path.read_text(encoding="utf-8")
    assert "test_copy_result_tree_promotes_triage_04_checklist" in text


@pytest.mark.parametrize(
    "workflow,agent,expect_terminal",
    [
        ("lci-triage-04", "executor", True),
        ("lci-mapping-04", "executor", False),
        ("bom-extract-04", "executor", False),
    ],
)
def test_assistant_settle_terminal_flag_scoped_to_triage04(
    tmp_path: Path, workflow: str, agent: str, expect_terminal: bool
) -> None:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    _, nodes = load_workflow(REPO, workflow)
    node = nodes[0]
    driver = PiDriver(REPO, MODEL, credentials_dir=tmp_path / "creds")
    req = TurnRequest(
        run_id="r1",
        session_key="s1",
        node=node,
        agent=agent,
        attempt=1,
        workspace=ws,
        prompt="u",
        resume=False,
        extra={"system": "sys"},
    )
    spec, _ = driver.launch_spec(req)
    settle = spec.turn_context["settle"]
    assert settle["require_submit"] is (agent != "executor" or node.kind(agent) is not None)
    if agent == "executor" and node.kind(agent) is None:
        assert bool(settle.get("max_turns_allow_terminal_turn")) is expect_terminal
        assert "deliverable_files" not in settle


def test_lci_triage_01_uses_official_rule_not_agentic() -> None:
    _, nodes = load_workflow(REPO, "lci-triage-01")
    node = nodes[0]
    assert "rules/lca/pcfbench-triage-official.yaml" in node.agents["executor"].rules
    assert AGENTIC_RULE not in node.agents["executor"].rules


def test_injector_includes_skill_path_for_triage04_executor() -> None:
    """Prompt build wires skill file path; synthetic plan content is benchmark-owned."""
    from backend.workflow.config import load_spec

    _, nodes = load_workflow(REPO, "lci-triage-04")
    node = nodes[0]
    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    inj = Injector(REPO)
    user = inj(node, "executor", 1, None, specs)
    assert "lci-triage-04" in user