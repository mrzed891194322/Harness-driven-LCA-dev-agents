"""04 business-norm checks. T1 and 01 stay on the previous wording."""

from __future__ import annotations

from pathlib import Path

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.access import compute_scope
from backend.workflow.config import load_workflow
from backend.workflow.inject import Injector
from backend.workflow.pi_driver import PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")
CHECK = "mcp__pcfbench_picklist_check__check_picklist"
FLOW = REPO / ".benchmark/lci/harness/tools/skills/lci-triage-flow-04/SKILL.md"
REVIEW = REPO / ".benchmark/lci/harness/tools/skills/lci-triage-review/SKILL.md"
MAP_FLOW = REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-flow-04/SKILL.md"
MAP_REVIEW = REPO / ".benchmark/lci/harness/tools/skills/lci-mapping-review/SKILL.md"
EVIDENCE = REPO / ".benchmark/lci/harness/tools/skills/pcfbench-review-evidence/SKILL.md"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_multiple_candidates_are_not_a_forced_reject() -> None:
    evidence = _text(EVIDENCE)
    review = _text(MAP_REVIEW)
    # 授权规范：可接受集合不同、单一字符串不同，本身都不是 reject。
    assert "可接受集合不同本身不是 reject 理由" in evidence
    assert "单一首选字符串不一致，本身不是 reject 理由" in evidence
    assert "必须 approve" in evidence and "必须 reject" in evidence
    assert "只有证实规则违例才必须 reject" in evidence
    assert "where" in evidence and "problem" in evidence and "expected" in evidence
    assert "待核实" in evidence and "不要求 reject" in evidence
    assert "可接受集合不同本身不是 reject 理由" in review
    assert "1–3" in review
    assert "不得 approve" in review


def test_triage_exemption_is_narrow_and_not_unconditional() -> None:
    flow = _text(FLOW)
    review = _text(REVIEW)
    for text in (flow, review):
        assert "同一化学本体" in text
        assert "干湿" in text
        assert "公共电网" in text
        assert "not_mentioned" in text
        assert "不要把所有外购复杂品一律判 false" in text
        assert "无法定量拆解本身不是 true" in text
        assert "不能因为" in text and "任意采购判为 true" in text
        assert "物理" in text and "套件" in text
    assert "只有证实规则违例才 reject" in review
    assert "不要求 reject" in review


def test_mapping_search_and_fallback_wording() -> None:
    flow = _text(MAP_FLOW)
    assert "默认上限是 25" in flow
    assert "显式传入 25" in flow
    assert "不要把合理的再生目标一律降权" in flow
    assert "product_information" in flow
    assert "通用兜底" in flow and "不得无条件改用通用兜底" in flow
    assert "不要写具体商品到条目的对照表" in flow
    assert "1–3" in flow


def test_t1_and_01_do_not_gain_the_new_wording() -> None:
    inj = Injector(REPO)
    markers = ("check_picklist", "同一化学本体", "可接受集合不同本身不是", "公共电网")
    for workflow in ("bom-extract-04", "lci-triage-01", "lci-mapping-01"):
        _, nodes = load_workflow(REPO, workflow)
        node = nodes[0]
        for agent in node.agents:
            system = inj.system(node, agent)
            for marker in markers:
                assert marker not in system, (workflow, agent, marker)
            assert "pcfbench_picklist_check" not in node.agents[agent].tools.plugins


def test_check_permission_is_readonly_on_04(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    driver = PiDriver(REPO, MODEL, credentials_dir=tmp_path / "creds")
    for workflow, artifact in (
        ("lci-triage-04", "artifacts/triage"),
        ("lci-mapping-04", "artifacts/mapping"),
    ):
        _, nodes = load_workflow(REPO, workflow)
        node = nodes[0]
        for agent in ("reviewer", "executor"):
            req = TurnRequest(
                run_id="biz",
                session_key=f"{node.run_key}.{agent}",
                node=node,
                agent=agent,
                attempt=1,
                workspace=ws,
                prompt="u",
                resume=False,
                extra={"system": "sys"},
            )
            spec, _ = driver.launch_spec(req)
            allowed = spec.permission_policy.allowed_tools
            assert CHECK in allowed
            assert "mcp__pcfbench_picklist_check__*" not in allowed
        scope = compute_scope(
            REPO, node, "reviewer", node.agents["reviewer"].access, workspace=ws
        )
        assert not any(artifact in glob for glob in scope.write_globs)
