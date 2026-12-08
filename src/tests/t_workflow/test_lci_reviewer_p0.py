"""T2/T3 04 reviewer tools, evidence order, and picklist path. No model calls."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.access import compute_scope
from backend.workflow.historical_submit_audit import LEGACY_SUBMIT_TOOL_ID
from backend.workflow.config import load_spec, load_workflow
from backend.workflow.inject import Injector, render_session_injection_md
from backend.workflow.pi_driver import PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")
RIGHT = "harness/knowledge/inputs/ecoinvent_picklist.jsonl"
# fourfix-business-20261117: 04 审核者额外获得只读 check_picklist。
# 字符串不同不再强制 reject，但可核事实的必须 approve / 必须 reject 仍保留。
READONLY = (
    "mcp__pcfbench_ecoinvent__search_ecoinvent",
    "mcp__pcfbench_ecoinvent__inspect_ecoinvent",
    "mcp__pcfbench_picklist_check__check_picklist",
)

PROMPT_FILES = [
    REPO / ".benchmark/lci/harness/tools/skills/pcfbench-executor-note/SKILL.md",
    REPO / ".benchmark/lci/harness/tools/skills/pcfbench-review-evidence/SKILL.md",
    REPO / ".benchmark/lci/harness/tools/skills/lci-triage-flow-04/SKILL.md",
    REPO / ".benchmark/lci/harness/tools/skills/lci-triage-review/SKILL.md",
    REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-flow-04/SKILL.md",
    REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-review/SKILL.md",
    REPO / "harness/rules/lca/pcfbench-triage-agentic.yaml",
    REPO / "harness/rules/lca/pcfbench-mapping-agentic.yaml",
    REPO / "harness/rules/lca/pcfbench-triage-official.yaml",
    REPO / "harness/rules/lca/pcfbench-mapping-official.yaml",
    REPO / ".benchmark/lci/harness/workflows/agents/lci-triage-executor-04.yaml",
    REPO / ".benchmark/lci/harness/workflows/agents/lci-triage-reviewer-04.yaml",
    REPO / ".benchmark/lci/harness/workflows/agents/lci-mapping-executor-04.yaml",
    REPO / ".benchmark/lci/harness/workflows/agents/lci-mapping-reviewer-04.yaml",
]


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _req(ws: Path, node, agent: str, attempt: int = 1):
    return TurnRequest(
        run_id="p0",
        session_key=f"{node.run_key}.{agent}",
        node=node,
        agent=agent,
        attempt=attempt,
        workspace=ws,
        prompt="u",
        resume=attempt > 1,
        extra={"system": "sys"},
    )


def test_reviewer_injection_mounts_search_and_blocks_deliverable_write(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    driver = PiDriver(REPO, MODEL, credentials_dir=tmp_path / "creds")
    inj = Injector(REPO, workspace=ws)
    for workflow, artifact in (
        ("lci-triage-04", "artifacts/triage"),
        ("lci-mapping-04", "artifacts/mapping"),
    ):
        _, nodes = load_workflow(REPO, workflow)
        node = nodes[0]
        review, _ = driver.launch_spec(_req(ws, node, "reviewer"))
        execute, _ = driver.launch_spec(_req(ws, node, "executor"))
        allowed = review.permission_policy.allowed_tools
        for tool in READONLY:
            assert tool in allowed
            assert tool in inj.system(node, "reviewer")
        assert "edit" not in allowed
        assert "read" in allowed and "ls" in allowed and "grep" in allowed
        assert "lca_harness" in review.mcp_bindings and "submit" not in review.mcp_bindings
        assert node.spec_binding(REPO, "reviewer").on_enter["review_target"]
        assert "mcp__lca_harness__submit" in execute.permission_policy.allowed_tools
        assert LEGACY_SUBMIT_TOOL_ID not in execute.permission_policy.allowed_tools
        assert "edit" in execute.permission_policy.allowed_tools
        assert "mcp__pcfbench_ecoinvent__*" in execute.permission_policy.allowed_tools
        scope = compute_scope(
            REPO, node, "reviewer", node.agents["reviewer"].access, workspace=ws
        )
        assert not any(artifact in g for g in scope.write_globs)
        assert any(g.endswith("/reviewer/**") for g in scope.write_globs)
        report = inj.build_session_injection_report(
            node, "reviewer", attempt=1, user_prompt="<plan>synthetic</plan>", run_id="p0"
        )
        assert report["sections"]["tools"]["mcp_tools"] == list(READONLY)
        file_tools = report["sections"]["tools"]["file_tools"]
        assert "edit" not in file_tools
        assert "mcp__lca_harness__submit" in file_tools
        md = render_session_injection_md(report)
        for tool in READONLY:
            assert tool in md
        system = report["sections"]["system_prompt"]["content"]
        assert "无 `search_ecoinvent`" not in system
        assert "本角色无 `search_ecoinvent`" not in system
        assert "不提交交付物" in system
        assert RIGHT in system


def test_picklist_path_is_only_the_inputs_file() -> None:
    for path in PROMPT_FILES:
        rest = _text(path).replace(RIGHT, "")
        assert "ecoinvent_picklist.jsonl" not in rest, path.name


def test_prompts_agree_that_reviewer_can_search() -> None:
    inj = Injector(REPO)
    for workflow in ("lci-triage-04", "lci-mapping-04"):
        _, nodes = load_workflow(REPO, workflow)
        system = inj.system(nodes[0], "reviewer")
        assert "search_ecoinvent" in system and "inspect_ecoinvent" in system
        assert "Executor and reviewer both have these read-only tools" in system
        assert "must not write or submit the deliverable" in system
        assert "无 `search_ecoinvent`" not in system


def test_skills_and_rules_have_no_case_or_gold() -> None:
    banned = ("glycine", "jute", "silicon", "cationic", "polyvinyl", "NaCl", "SXS", "金标")
    for path in PROMPT_FILES:
        text = _text(path)
        assert re.search(r"(?i)(map|triage)-[0-9a-f]{8}", text) is None
        for word in banned:
            assert word not in text
        assert "expected_output" not in text
        assert "gold_options" not in text


def test_shared_evidence_skill_requires_independent_ruling_then_compare() -> None:
    evidence = _text(REPO / ".benchmark/lci/harness/tools/skills/pcfbench-review-evidence/SKILL.md")
    note = _text(REPO / ".benchmark/lci/harness/tools/skills/pcfbench-executor-note/SKILL.md")
    assert "先写入审核笔记" in evidence or "在读交付物之前" in evidence
    assert "should_map" in evidence and "reference_product_name" in evidence
    assert "必须 reject" in evidence and "必须 approve" in evidence
    assert "where" in evidence and "problem" in evidence and "expected" in evidence
    assert "工具失败" in evidence
    assert "不得因为已经 reject 过" in evidence
    assert "executor/notes.md" in note and "不是交付物" in note
    assert "checklist.json" not in note
    assert "组成类型" in _text(REPO / ".benchmark/lci/harness/tools/skills/lci-triage-flow-04/SKILL.md")
    assert "reference_product_name" in _text(REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-flow-04/SKILL.md")


def test_rereview_keeps_t1_wording(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    inj = Injector(REPO, workspace=ws)
    for workflow, marker in (
        ("bom-extract-04", "请重读当前交付文件"),
        ("lci-triage-04", "重新独立裁定"),
        ("lci-mapping-04", "重新独立裁定"),
    ):
        _, nodes = load_workflow(REPO, workflow)
        node = nodes[0]
        specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
        first = inj(node, "reviewer", 1, "ISSUE-MARKER", specs)
        second = inj(node, "reviewer", 2, "ISSUE-MARKER", specs)
        assert "<re_review>" not in first
        assert marker in second and "ISSUE-MARKER" in second
        assert "必须再次调用 mcp__lca_harness__submit" in second
        if workflow.startswith("lci-"):
            assert "请重读当前交付文件" not in second
        else:
            assert "重新独立裁定" not in second


def test_t1_reviewer_does_not_gain_search_line() -> None:
    _, nodes = load_workflow(REPO, "bom-extract-04")
    node = nodes[0]
    system = Injector(REPO).system(node, "reviewer")
    assert "MCP 工具：" not in system
    assert "search_ecoinvent" not in system
    assert node.agents["reviewer"].tools.skills == [".benchmark/bom/harness/tools/skills/bom-claims-review"]
    assert node.agents["reviewer"].tools.plugins == ["bom_claims_check"]
    assert node.agents["reviewer"].tools.mcp_allow == {}
    raw = yaml.safe_load(
        (REPO / ".benchmark/bom/harness/workflows/nodes/bom-extract-04.yaml").read_text(encoding="utf-8")
    )
    assert "search_ecoinvent" not in yaml.safe_dump(raw, allow_unicode=True)
