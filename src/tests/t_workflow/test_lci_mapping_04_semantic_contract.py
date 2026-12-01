"""Offline text contract for T3-04 P0a / P1a / P1b (not model accuracy).

Checks that executor and reviewer skills ship the same four-column comparison and
symmetric specific-name / broader-class boundary, that the reviewer's set exemption
is tightened only by a targeted inspect plus quotable conflict, and that no case
names or gold answers leak into the prompts.
"""

from __future__ import annotations

import re

from backend.workflow.config import load_rule, load_workflow
from backend.workflow.inject import Injector
from tests.t_workflow.conftest import REPO

SKILLS = REPO / ".benchmark/lci/harness/tools/skills"
MAP_FLOW = SKILLS / "lci-mapping-flow-04/SKILL.md"
MAP_REVIEW = SKILLS / "lci-mapping-review/SKILL.md"
EVIDENCE = SKILLS / "pcfbench-review-evidence/SKILL.md"
EXEC_NOTE = SKILLS / "pcfbench-executor-note/SKILL.md"
MAP_REVIEWER_AGENT = REPO / ".benchmark/lci/harness/workflows/agents/lci-mapping-reviewer-04.yaml"
MAPPING_RULE = "rules/lca/pcfbench-mapping-agentic.yaml"

FOUR_COLUMNS = ("采购实体身份", "功能与核心化学/材料结构", "交付形态与浓度/等级", "制造阶段")


def _t(path) -> str:
    return path.read_text(encoding="utf-8")


def test_t3_p0a_four_column_best_vs_strongest_alternative() -> None:
    flow = _t(MAP_FLOW)
    review = _t(MAP_REVIEW)
    assert "「最佳 vs 最强替代」四列对照" in flow
    for col in FOUR_COLUMNS:
        assert col in flow and col in review
    assert "最贴近的同族专名" in flow and "上位通用类" in flow
    assert "额外假定了什么题面未写的事实" in flow


def test_t3_p0a_symmetric_boundary_is_paired_in_both_roles() -> None:
    flow = _t(MAP_FLOW)
    review = _t(MAP_REVIEW)
    rule = load_rule(REPO, MAPPING_RULE).prompt
    # (a) stated form/grade → specific name; (b) no component-for-system / no added stage;
    # (c) minimal extra assumptions both ways; (d) bare short names: no special cases.
    assert "题面明示则选专名" in flow
    assert "不得退回宽泛通名" in flow
    assert "局部组分冒充复配药剂或催化体系" in flow
    assert "不得把供应商服务或下游工序叠加" in flow
    assert "额外错误假设最小化" in flow and "额外错误假设最小化" in review
    for text in (flow, review):
        assert "不得无条件改用通用兜底" in text
        assert "也不得无条件改用最贴近的专名" in text
    assert "不为个别写法加特例" in flow
    # Supplier / downstream cues stay disambiguation only (rule 3).
    assert "只用于跨领域消歧" in flow
    assert "do not adopt the closest specific name unconditionally" in rule
    assert "do not adopt the generic fallback unconditionally" in rule.lower() or (
        "Do not adopt the generic fallback unconditionally" in rule
    )


def test_t3_p1b_outside_set_requires_targeted_inspect_and_quotable_conflict() -> None:
    review = _t(MAP_REVIEW)
    evidence = _t(EVIDENCE)
    agent = _t(MAP_REVIEWER_AGENT)
    rule = load_rule(REPO, MAPPING_RULE).prompt
    assert "交付名不在可接受集合内时，必须定向核验" in review
    assert "对该交付名做 `inspect_ecoinvent`" in review
    assert "采购实体错位" in review and "题面未写的下游工序" in review and "明示属性冲突" in review
    # Exemption still protects reasonable proxies.
    assert "可接受集合不同本身不是 reject 理由" in review
    assert "不要按集合差异一刀切退回" in review
    assert "交付名不在集合内时，必须先对该交付名做定向 `inspect_ecoinvent`" in evidence
    assert "定向 `inspect_ecoinvent`" in agent
    assert "If it is outside the set, inspect it before deciding" in rule


def test_t3_p1a_routed_retrieval_keeps_generic_and_family_candidates() -> None:
    flow = _t(MAP_FLOW)
    assert "检索分路" in flow
    for route in ("原词 / 商品名", "采购对象 + 功能", "材料 / 化学家族上位词", "加工形态"):
        assert route in flow
    assert "上位通用 / 同族基准候选" in flow
    assert "`candidates`" in flow and "`matched_by`" in flow
    # Existing 25-cap contract unchanged.
    assert "默认上限是 25" in flow and "显式传入 25" in flow
    assert "candidates list" in load_rule(REPO, MAPPING_RULE).prompt


def test_t3_p0b_light_trace_in_notes() -> None:
    assert "首稿结论" in _t(EXEC_NOTE)
    assert "审核结果" in _t(MAP_REVIEW)


def test_t3_04_prompts_are_case_free_and_t2_markers_stay_out() -> None:
    banned = (
        "金标", "glycine", "jute", "silicon", "cationic", "polyvinyl", "NaCl", "SXS",
        "map-", "triage-", "gold", "plating", "printed", "triethyl", "offset",
    )
    rule = load_rule(REPO, MAPPING_RULE).prompt
    for text in (_t(MAP_FLOW), _t(MAP_REVIEW), rule):
        for word in banned:
            assert word not in text, word
        assert re.search(r"(?i)(map|triage)-[0-9a-f]{8}", text) is None
        assert "功能部件" not in text and "封闭名单" not in text


def test_t2_t3_04_workflows_load_and_render_without_t1_changes() -> None:
    inj = Injector(REPO)
    for workflow in ("lci-triage-04", "lci-mapping-04"):
        _, nodes = load_workflow(REPO, workflow)
        node = nodes[0]
        assert set(node.agents) == {"orchestrator", "executor", "reviewer"}
        for agent in node.agents:
            assert inj.system(node, agent)
    _, bom_nodes = load_workflow(REPO, "bom-extract-04")
    for agent in bom_nodes[0].agents:
        system = inj.system(bom_nodes[0], agent)
        assert "四列对照" not in system and "双向反证" not in system
        assert "search_ecoinvent" not in system
