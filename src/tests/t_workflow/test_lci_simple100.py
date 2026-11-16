"""Offline contracts for the T2/T3 100-turn loop: feedback, schema, and no artifact bypass."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from backend.workflow.config import load_spec, load_workflow
from backend.workflow.events import EventLog
from backend.workflow.inject import Injector
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.turn import TurnResult
from tests.t_workflow.conftest import REPO

FLOW = REPO / "harness/tools/skills/lci-triage-flow-04/SKILL.md"
REVIEW = REPO / "harness/tools/skills/lci-triage-review/SKILL.md"
MAP_FLOW = REPO / "harness/tools/skills/lci-mapping-flow-04/SKILL.md"
MAP_REVIEW = REPO / "harness/tools/skills/lci-mapping-review/SKILL.md"
EXEC_NOTE = REPO / "harness/tools/skills/pcfbench-executor-note/SKILL.md"
REVIEW_EVIDENCE = REPO / "harness/tools/skills/pcfbench-review-evidence/SKILL.md"

# Diagnostic materials and case ids must not become skill rules.
_BANNED = (
    "glycine",
    "jute",
    "silicon",
    "cationic",
    "polyvinyl",
    "NaCl",
    "SXS",
    "map-",
    "triage-",
)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _builder(ws: Path):
    inj = Injector(REPO, workspace=ws)

    def build(node, agent, attempt, feedback, specs, context=None):
        return inj(node, agent, attempt, feedback, specs, context or {})

    return build


class Script:
    def __init__(self, steps: list) -> None:
        self.steps = list(steps)
        self.reqs = []

    def run_turn(self, req):
        self.reqs.append(req)
        action = self.steps.pop(0)
        return action(req) if callable(action) else action


def _ctx(ws: Path, driver) -> NodeContext:
    return NodeContext(
        workspace=ws,
        run_id="simple100",
        driver=driver,
        prompt_builder=_builder(ws),
        specs={},
        events=EventLog(ws),
        host_checks=lambda _node: [],
        retry_interval=0,
    )


def _run(workflow: str, script: Script, ws: Path, monkeypatch) -> None:
    monkeypatch.setattr("backend.workflow.node_graph.review_claims_gate_errors", lambda *_a, **_k: [])
    _, nodes = load_workflow(REPO, workflow)
    node = nodes[0]
    ctx = _ctx(ws, script)
    ctx.specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    outcome = NodeGraph(node, ctx).run()
    assert outcome.kind == "passed", outcome
    assert script.steps == []


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    return ws


def test_assign_summary_reaches_executor_and_keeps_reviewer_issues(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    issue = "ISSUE-MARKER-必要缺口"
    summary = "SUMMARY-MARKER-删除多余字段"
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "FIRST-ONLY-开场"}),
        TurnResult(submit=None),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审核"}),
        TurnResult(submit={
            "verdict": "reject",
            "issues": [{"where": "rationale", "problem": issue, "expected": "补证据"}],
        }),
        TurnResult(submit={"status": "assign_executor", "summary": summary}),
        TurnResult(submit=None),
        TurnResult(submit={"status": "assign_reviewer", "summary": "复审"}),
        TurnResult(submit={"verdict": "approve", "comment": "缺口已有证据"}),
        TurnResult(submit={"status": "done", "summary": "done", "artifacts": ["triage/triage.json"]}),
    ])
    _run("lci-triage-04", script, ws, monkeypatch)
    executors = [r for r in script.reqs if r.agent == "executor"]
    assert len(executors) == 2
    assert executors[0].resume is False and executors[1].resume is True
    assert executors[0].session_key == executors[1].session_key
    assert executors[0].attempt == 1 and executors[1].attempt == 2
    assert "FIRST-ONLY-开场" not in executors[0].prompt
    assert "<rework>" not in executors[0].prompt
    assert "<rework>" in executors[1].prompt
    assert issue in executors[1].prompt
    assert summary in executors[1].prompt
    assert "编排者派工说明" in executors[1].prompt


def test_rework_summary_arrives_without_a_reviewer_reject(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    summary = "SUMMARY-ONLY-只留 process_name"
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "第 1 轮"}),
        TurnResult(submit=None),
        TurnResult(submit={"status": "assign_executor", "summary": summary}),
        TurnResult(submit=None),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审核"}),
        TurnResult(submit={"verdict": "approve", "comment": "ok"}),
        TurnResult(submit={"status": "done", "summary": "done", "artifacts": ["mapping/mapping.json"]}),
    ])
    _run("lci-mapping-04", script, ws, monkeypatch)
    executors = [r for r in script.reqs if r.agent == "executor"]
    assert executors[1].resume is True
    assert executors[0].session_key == executors[1].session_key
    assert summary in executors[1].prompt
    assert "<rework>" in executors[1].prompt
    assert "第 1 轮" not in executors[0].prompt


def test_t1_assign_summary_is_not_copied_into_executor_prompt(tmp_path: Path, monkeypatch) -> None:
    ws = _ws(tmp_path)
    script = Script([
        TurnResult(submit={"status": "assign_executor", "summary": "BOM-FIRST"}),
        TurnResult(submit=None),
        TurnResult(submit={"status": "assign_executor", "summary": "BOM-REWORK-MARKER"}),
        TurnResult(submit=None),
        TurnResult(submit={"status": "assign_reviewer", "summary": "派审核"}),
        TurnResult(submit={"verdict": "approve", "comment": "ok"}),
        TurnResult(submit={"status": "done", "summary": "done", "artifacts": ["bom/claims.json"]}),
    ])
    _run("bom-extract-04", script, ws, monkeypatch)
    executors = [r for r in script.reqs if r.agent == "executor"]
    assert executors[1].resume is True
    assert executors[0].session_key == executors[1].session_key
    assert "BOM-REWORK-MARKER" not in executors[1].prompt
    assert "编排者派工说明" not in executors[1].prompt


def test_tool_use_budget_failure_does_not_pass_on_existing_artifact(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("backend.workflow.node_graph.review_claims_gate_errors", lambda *_a, **_k: [])
    ws = _ws(tmp_path)
    _, nodes = load_workflow(REPO, "lci-triage-04")
    node = nodes[0]
    target = ws / "artifacts/triage/triage.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"should_map": True, "rationale": "written before the budget abort"}, ensure_ascii=False),
        encoding="utf-8",
    )

    class Driver:
        def __init__(self) -> None:
            self.roles: list[str] = []

        def run_turn(self, req):
            self.roles.append(req.agent)
            if req.agent == "orchestrator":
                return TurnResult(submit={"status": "assign_executor", "summary": "go"})
            return TurnResult(submit=None, aborted=True, abort_reason="max_turns")

    driver = Driver()
    ctx = _ctx(ws, driver)
    ctx.specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    outcome = NodeGraph(node, ctx).run()
    assert outcome.kind == "failed"
    assert "max_turns" in outcome.reason
    assert target.is_file()
    assert driver.roles == ["orchestrator", "executor"]


def test_mapping_schema_matches_01_minimum() -> None:
    s01 = load_spec(REPO, ".benchmark/lci/harness/specs/lci-mapping-01.yaml")
    s04 = load_spec(REPO, ".benchmark/lci/harness/specs/lci-mapping-04.yaml")
    t01 = load_spec(REPO, ".benchmark/lci/harness/specs/lci-triage-01.yaml")
    t04 = load_spec(REPO, ".benchmark/lci/harness/specs/lci-triage-04.yaml")
    assert s04.schema_["properties"] == s01.schema_["properties"]
    assert s04.schema_["required"] == s01.schema_["required"]
    assert "mapping_deliverable" not in s04.prompt
    assert "selection_reason" not in json.dumps(s04.schema_)
    assert t04.schema_["properties"] == t01.schema_["properties"]
    assert "checklist" not in t04.prompt


@pytest.mark.parametrize(
    "path", [FLOW, REVIEW, MAP_FLOW, MAP_REVIEW, EXEC_NOTE, REVIEW_EVIDENCE]
)
def test_skills_drop_checklist_and_case_specials(path: Path) -> None:
    text = _text(path)
    assert "checklist.json" not in text
    assert "decision_preview" not in text
    for banned in _BANNED:
        assert banned not in text
    assert re.search(r"(?i)(map|triage)-[0-9a-f]{8}", text) is None


def test_t2_skill_keeps_composition_and_proxy_rules() -> None:
    flow = _text(FLOW)
    review = _text(REVIEW)
    assert "采购粒度" in flow
    assert "合理的整体代理" in flow
    assert "本身不等于必须分解" in flow
    assert "必要缺口" in review and "不得 approve" in review


def test_t3_skill_does_not_treat_first_hit_as_correct() -> None:
    flow = _text(MAP_FLOW)
    review = _text(MAP_REVIEW)
    assert "检索结果只是候选，不是结论" in flow
    assert "排名靠前（含第一名）不能单独证明该名称正确" in flow
    assert "合理代理" in flow
    assert "第一名必须" not in flow
    assert "排名第一不能单独证明该名称正确" in review
    assert "必要缺口" in review and "不得 approve" in review
