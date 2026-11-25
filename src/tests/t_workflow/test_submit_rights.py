"""r20a: write vs submit orthogonality + inject_when global rules + bom tier matrix."""
from __future__ import annotations

import pytest

from backend.workflow.config import default_flow, load_spec, load_workflow
from backend.workflow.inject import Injector
from backend.workflow.pi_driver import effective_file_tools
from tests.t_workflow.conftest import REPO


def test_trio_default_flow_starts_at_orchestrator_hub():
    flow = default_flow({"orchestrator": 1, "executor": 1, "reviewer": 1})
    assert flow["start"] == "orchestrator"
    whens = {(e["from"], e.get("when")) for e in flow["edges"]}
    assert ("orchestrator", "assign_executor") in whens
    assert ("orchestrator", "assign_reviewer") in whens
    assert ("executor", "done") in whens
    assert ("executor", "blocked") in whens


@pytest.mark.parametrize("tier", ["02", "03", "04"])
def test_bom_tier_tools_and_submit_prompt_matrix(tier):
    inj = Injector(REPO)
    _, n01 = load_workflow(REPO, "bom-extract-01")
    _, trio = load_workflow(REPO, f"bom-extract-{tier}")
    node = trio[0]
    for thin in (n01[0],):
        agent = "executor"
        assert thin.is_writer(agent) and thin.spec_binding(REPO, agent).form == "workspace"
        assert "write" in effective_file_tools(thin, agent, root=REPO)
        sys = inj.system(thin, agent)
        assert "# 交卷\n" in sys
        report = inj.build_session_injection_report(thin, agent, attempt=1, user_prompt="u", run_id="m")
        ft = report["sections"]["tools"]["file_tools"]
        assert "mcp__harness_work__submit" in ft

    assert not node.is_writer("orchestrator") and node.spec_binding(REPO, "orchestrator").id == "orchestrate"
    assert node.is_writer("executor") and node.spec_binding(REPO, "executor").form == "workspace"
    assert "submit" not in effective_file_tools(node, "executor", root=REPO)
    assert "write" in effective_file_tools(node, "executor", root=REPO)
    assert effective_file_tools(node, "orchestrator", root=REPO) == ["read", "ls", "grep", "find"]
    assert "write" in effective_file_tools(node, "reviewer", root=REPO)

    ex_sys = inj.system(node, "executor", specs={p.spec: load_spec(REPO, p.spec) for p in node.produces})
    assert "完成时调用 mcp__harness_work__submit" in ex_sys
    assert "# 交卷\n" in ex_sys

    specs_map = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    orch_sys = inj.system(node, "orchestrator", specs=specs_map)
    assert "# 交卷\n" in orch_sys
    assert "<spec id=orchestrate version=1.0.0 form=receipt>" in orch_sys
    assert "<spec id=review-verdict version=1.0.0 form=receipt>" in inj.system(node, "reviewer")
    assert "assign_executor" in orch_sys

    ex_report = inj.build_session_injection_report(node, "executor", attempt=1, user_prompt="u", run_id="m")
    assert "mcp__harness_work__submit" in ex_report["sections"]["tools"]["file_tools"]
    orch_report = inj.build_session_injection_report(node, "orchestrator", attempt=1, user_prompt="u", run_id="m")
    assert "mcp__harness_work__submit" in orch_report["sections"]["tools"]["file_tools"]
    assert "write" not in orch_report["sections"]["tools"]["file_tools"]

    # 01 snapshot unchanged shape
    r01 = inj.build_session_injection_report(n01[0], "executor", attempt=1, user_prompt="u", run_id="m")
    assert "mcp__harness_work__submit" in r01["sections"]["tools"]["file_tools"]
