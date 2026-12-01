"""Offline contract for T2-04 semantics and scoped assistant turn budget (not model accuracy)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_rule, load_spec, load_workflow
from backend.workflow.inject import Injector
from backend.workflow.pi_driver import PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")

FLOW_SKILL = REPO / ".benchmark/lci/harness/tools/skills/lci-triage-flow-04/SKILL.md"
REVIEW_SKILL = REPO / ".benchmark/lci/harness/tools/skills/lci-triage-review/SKILL.md"
AGENTIC_RULE = "rules/lca/pcfbench-triage-agentic.yaml"
MAPPING_RULE = "rules/lca/pcfbench-mapping-agentic.yaml"

# Fictitious materials only — not from the 65-case diagnostic set.
SYNTHETIC_PAIRS = {
    "alternative": ("fictive-X or fictive-Y (either)", "替代选择"),
    "joint": ("fictive-X and fictive-Y (both required)", "共同组成"),
    "unknown": ("fictive-blend-Z, composition undisclosed", "未知配方"),
}

# Text-contract pairs for evidence / review (no runtime classifier).
REVIEW_EVIDENCE_PAIRS = [
    ("explicit_cover", "not_mentioned"),
    ("explicit_conflict", "一部分材料或工序"),
    ("分解未闭合", "改判 true"),
    ("不得因未覆盖其余分支", "不要默认拒绝"),
]


def _skill_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_batch_mod():
    path = REPO / ".benchmark/scripts/run_batch.py"
    spec = importlib.util.spec_from_file_location("run_batch", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _copy_triage04_result(tmp_path: Path, monkeypatch, *, triage: dict, checklist: dict) -> Path:
    m = _run_batch_mod()
    repo = tmp_path / "repo"
    (repo / ".benchmark").mkdir(parents=True)
    monkeypatch.setattr(m, "REPO", repo)
    workspace = tmp_path / "workspace"
    triage_path = workspace / "artifacts/triage/triage.json"
    triage_path.parent.mkdir(parents=True, exist_ok=True)
    triage_path.write_text(json.dumps(triage, ensure_ascii=False) + "\n", encoding="utf-8")
    cl_src = workspace / "runs/lci-triage-04/executor/checklist.json"
    cl_src.parent.mkdir(parents=True, exist_ok=True)
    cl_src.write_text(json.dumps(checklist, ensure_ascii=False) + "\n", encoding="utf-8")
    return m.copy_result_tree(
        "pcf",
        "sub",
        "case-1",
        "run-abc",
        workspace,
        {"status": "done"},
        {"workflow": "lci-triage-04"},
        workflow="lci-triage-04",
    )


@pytest.mark.parametrize("kind", SYNTHETIC_PAIRS)
def test_executor_skill_documents_fictitious_composition_pairs(kind: str) -> None:
    """Skill embeds paired fictitious or/and/unknown examples — not model understanding."""
    snippet, label = SYNTHETIC_PAIRS[kind]
    text = _skill_text(FLOW_SKILL)
    assert snippet in text
    assert label in text
    assert "NaCl" not in text and "SXS" not in text


def test_composition_semantics_live_in_t2_04_skills_not_shared_agentic_rule() -> None:
    rule = load_rule(REPO, AGENTIC_RULE).prompt
    mapping = load_rule(REPO, MAPPING_RULE).prompt
    skill = _skill_text(FLOW_SKILL)
    assert "Alternative choices" not in rule
    assert "替代选择" in skill
    assert "共同组成" in skill
    assert "Joint composition" not in mapping


def test_reviewer_evidence_and_flip_prompt_pairs_in_skill_text() -> None:
    """Paired concepts documented in reviewer skill — text contract only."""
    text = _skill_text(REVIEW_SKILL)
    for a, b in REVIEW_EVIDENCE_PAIRS:
        assert a in text and b in text
    assert "product_information" in _skill_text(FLOW_SKILL)


def test_synthetic_market_in_plan_reaches_executor_injection(tmp_path: Path) -> None:
    """Build executor user message with fictitious MARKET in plan (prompt plumbing, not judgment)."""
    ws = tmp_path / "workspace"
    plan_dir = ws / "artifacts/plan"
    plan_dir.mkdir(parents=True)
    market = (
        "MARKET: fictive-X or fictive-Y (either). "
        "ROOT: fictive-root-context."
    )
    (plan_dir / "case.md").write_text(market, encoding="utf-8")
    _, nodes = load_workflow(REPO, "lci-triage-04")
    node = nodes[0]
    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    user = Injector(REPO, workspace=ws)(node, "executor", 1, None, specs)
    assert "fictive-X or fictive-Y" in user
    assert "fictive-root-context" in user


def test_copy_result_tree_keeps_final_triage_and_checklist_after_draft_overwrite(
    tmp_path: Path, monkeypatch
) -> None:
    """
    Host retains final triage.json + executor checklist after in-workspace revise.
    Per-attempt triage drafts are not archived by copy_result_tree (documented limit).
    """
    draft_checklist = {
        "axis_a": {"candidates": ["c1"], "reasonable_direct_match": "yes", "reason": "draft-a"},
        "axis_b": {"must_decompose_first": "yes", "reason": "draft-b"},
        "decision_preview": False,
    }
    final_checklist = {
        **draft_checklist,
        "axis_b": {"must_decompose_first": "no", "reason": "after-reviewer-reject"},
        "decision_preview": True,
    }
    workspace = tmp_path / "workspace"
    ws_cl = workspace / "runs/lci-triage-04/executor/checklist.json"
    ws_cl.parent.mkdir(parents=True, exist_ok=True)
    ws_cl.write_text(json.dumps(draft_checklist, ensure_ascii=False) + "\n", encoding="utf-8")
    triage_path = workspace / "artifacts/triage/triage.json"
    triage_path.parent.mkdir(parents=True, exist_ok=True)
    triage_path.write_text(
        json.dumps({"should_map": False, "rationale": "draft triage"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    ws_cl.write_text(json.dumps(final_checklist, ensure_ascii=False) + "\n", encoding="utf-8")
    triage_path.write_text(
        json.dumps({"should_map": True, "rationale": "final after reject"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    out = _copy_triage04_result(
        tmp_path,
        monkeypatch,
        triage={"should_map": True, "rationale": "final after reject"},
        checklist=final_checklist,
    )
    dest_cl = out / "runs/_run/notes/lci-triage-04/executor/checklist.json"
    dest_tri = out / "artifacts/triage/triage.json"
    assert dest_cl.is_file()
    assert json.loads(dest_cl.read_text(encoding="utf-8"))["decision_preview"] is True
    assert json.loads(dest_tri.read_text(encoding="utf-8"))["should_map"] is True
    assert "draft triage" not in dest_tri.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "workflow,agent,expect_terminal,expect_turns",
    [
        ("lci-triage-01", "executor", True, 100),
        ("lci-triage-04", "orchestrator", True, 100),
        ("lci-triage-04", "executor", True, 100),
        ("lci-triage-04", "reviewer", True, 100),
        ("lci-mapping-01", "executor", True, 100),
        ("lci-mapping-04", "orchestrator", True, 100),
        ("lci-mapping-04", "executor", True, 100),
        ("lci-mapping-04", "reviewer", True, 100),
        ("bom-extract-01", "executor", False, 100),
        ("bom-extract-04", "orchestrator", False, 100),
        ("bom-extract-04", "executor", False, 30),
        ("bom-extract-04", "reviewer", False, 100),
    ],
)
def test_terminal_turn_budget_is_t2_t3_only(
    tmp_path: Path, workflow: str, agent: str, expect_terminal: bool, expect_turns: int
) -> None:
    """Each T2/T3 agent dispatch is 100 turns and may stop naturally on the last one.

    T1 keeps its previous budget and the inclusive max_turns abort.
    """
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    _, nodes = load_workflow(REPO, workflow)
    node = nodes[0]
    driver = PiDriver(REPO, MODEL, credentials_dir=tmp_path / "creds")
    files = []
    settle = {}
    for attempt, resume in ((1, False), (2, True)):
        req = TurnRequest(
            run_id="r1",
            session_key=f"{node.run_key}.{agent}",
            node=node,
            agent=agent,
            attempt=attempt,
            workspace=ws,
            prompt="u",
            resume=resume,
            extra={"system": "sys"},
        )
        spec, _ = driver.launch_spec(req)
        settle = spec.turn_context["settle"]
        files.append(spec.session_storage["session_file"])
        assert settle["max_turns"] == expect_turns
        assert bool(settle.get("max_turns_allow_terminal_turn")) is expect_terminal
        assert "deliverable_files" not in settle
    assert files[0] == files[1]
    assert "lca_harness" in spec.mcp_bindings
    assert settle["require_submit"] is True


def test_attribute_comparison_stays_in_t2_skills_and_out_of_t1_t3() -> None:
    """R1–R5 live in the T2 triage rule and both T2 skills. T1 injection and T3 mapping stay clear."""
    flow = _skill_text(FLOW_SKILL)
    review = _skill_text(REVIEW_SKILL)
    rule = load_rule(REPO, AGENTIC_RULE).prompt
    mapping_rule = load_rule(REPO, MAPPING_RULE).prompt
    mapping_flow = _skill_text(REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-flow-04/SKILL.md")
    mapping_review = _skill_text(REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-review/SKILL.md")
    evidence = _skill_text(REPO / ".benchmark/lci/harness/tools/skills/pcfbench-review-evidence/SKILL.md")
    for phrase in ("not_mentioned", "explicit_conflict", "封闭", "功能部件"):
        assert phrase in flow
    # The prescribed review paragraph names this check as 一部分材料或工序, not 功能部件.
    for phrase in ("not_mentioned", "explicit_conflict", "封闭", "一部分材料或工序"):
        assert phrase in review
    assert "fictive-X or fictive-Y (either)" in flow
    assert "替代选择" in flow and "替代选择" in review
    assert "采购粒度" in flow
    assert "合理的整体代理" in flow
    assert "本身不等于必须分解" in flow
    assert "不得因未覆盖其余分支" in review
    assert "不要默认拒绝" in review
    assert "Apply these checks to the MARKET only" in rule
    assert "not_mentioned" in rule and "explicit_conflict" in rule
    assert "必须 reject" in evidence and "必须 approve" in evidence
    for text in (mapping_rule, mapping_flow, mapping_review):
        assert "功能部件" not in text
        assert "封闭名单" not in text
        assert "Apply these checks to the MARKET only" not in text
    banned = ("金标", "glycine", "jute", "silicon", "cationic", "polyvinyl", "NaCl", "SXS", "triage-")
    for text in (flow, review, rule):
        for word in banned:
            assert word not in text
    _, nodes = load_workflow(REPO, "bom-extract-04")
    node = nodes[0]
    inj = Injector(REPO)
    markers = (
        "explicit_conflict",
        "not_mentioned",
        "功能部件",
        "封闭名单",
        "Apply these checks to the MARKET only",
    )
    for agent in node.agents:
        system = inj.system(node, agent)
        for marker in markers:
            assert marker not in system


def test_lci_triage_01_uses_official_rule_not_agentic() -> None:
    _, nodes = load_workflow(REPO, "lci-triage-01")
    node = nodes[0]
    assert "rules/lca/pcfbench-triage-official.yaml" in node.agents["executor"].rules
    assert AGENTIC_RULE not in node.agents["executor"].rules


# --- T2-04 P0a / P1b / P1a text contract (paired, case-free) ---

EXEC_NOTE = REPO / ".benchmark/lci/harness/tools/skills/pcfbench-executor-note/SKILL.md"
EVIDENCE = REPO / ".benchmark/lci/harness/tools/skills/pcfbench-review-evidence/SKILL.md"
TRIAGE_REVIEWER_AGENT = REPO / ".benchmark/lci/harness/workflows/agents/lci-triage-reviewer-04.yaml"

FOUR_SECTIONS = (
    "A. 采购对象与组成关系",
    "B. 候选原文覆盖对照",
    "C. 商业规格免责 vs 实质冲突",
    "D. 双向反证",
)


def test_t2_p0a_executor_and_reviewer_share_four_section_template() -> None:
    flow = _skill_text(FLOW_SKILL)
    review = _skill_text(REVIEW_SKILL)
    for section in FOUR_SECTIONS:
        assert section in flow
    # Reviewer names the same four sections (short labels).
    for label in ("A 采购对象与组成关系", "B 候选原文覆盖对照", "C 商业规格免责 vs 实质冲突", "D 双向反证"):
        assert label in review
    assert "原文锚定对照" in flow


def test_t2_p0a_bidirectional_checks_ship_as_a_pair() -> None:
    """Anti-FP (true → partial/component objection) and anti-FN (false → family/proxy search)."""
    flow = _skill_text(FLOW_SKILL)
    review = _skill_text(REVIEW_SKILL)
    assert "拟判 true" in flow and "局部子件或单一组分" in flow and "缺少关键加工阶段" in flow
    assert "拟判 false" in flow and "材料家族 / 通用工业功能 / 任选分支之一" in flow
    assert "不得只做一条" in flow
    assert "not_mentioned 不升格为 explicit_conflict" in flow
    # Reviewer re-checks both directions.
    assert "只覆盖局部子件或单一组分" in review
    assert "材料家族 / 通用功能 / 任选分支之一" in review


def test_t2_p1b_reviewer_independent_first_and_direction_gate() -> None:
    review = _skill_text(REVIEW_SKILL)
    evidence = _skill_text(EVIDENCE)
    agent = TRIAGE_REVIEWER_AGENT.read_text(encoding="utf-8")
    assert "独立初判先行" in review
    assert review.index("独立初判先行") < review.index("再读 `artifacts/triage/triage.json`")
    assert "方向一致" in review and "方向相反" in review
    assert "必须定向 `inspect_ecoinvent` 双方所涉候选" in review
    assert "能引用这句原文才 reject" in review
    assert "引用不出这种原文时" in review and "approve" in review
    assert "独立初判" in evidence and "方向相反时" in evidence
    assert "独立初判" in agent and "方向相反" in agent


def test_t2_p1a_and_p0b_mentions_are_tool_level_not_case_level() -> None:
    flow = _skill_text(FLOW_SKILL)
    note = _skill_text(EXEC_NOTE)
    review = _skill_text(REVIEW_SKILL)
    assert "分路检索" in flow and "`candidates`" in flow and "`matched_by`" in flow
    assert "以 `inspect_ecoinvent` 返回的完整 `product_information` 原文为准" in flow
    assert "首稿结论" in note and "第 N 轮修改" in note
    assert "审核结果" in review
    rule = load_rule(REPO, AGENTIC_RULE).prompt
    assert "candidates list" in rule
