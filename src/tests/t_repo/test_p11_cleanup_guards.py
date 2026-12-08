"""P11 retirement inventory and end-to-end checks for host-owned feedback."""
import subprocess
from pathlib import Path

import pytest

from backend.workflow import layout, node_graph
from backend.workflow.config import Node, Rule, load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.historical_submit_audit import (
    HISTORICAL_SUBMIT_TOOL_IDS, LEGACY_SUBMIT_KIND_ENV, LEGACY_SUBMIT_TOOL_ID,
    LEGACY_WORK_SERVER_ENV, PRIOR_WORK_SERVER, PRIOR_WORK_SUBMIT_TOOL_ID,
)
from backend.workflow.inject import Injector
from backend.workflow.node_graph import NodeContext, NodeGraph, NodeState
from tests.t_workflow.conftest import make_node, node_ref, spec_ref, wf_root
from tests.t_workflow.fake_driver import FakeDriver, ISSUES

ROOT = Path(__file__).resolve().parents[3]
RETIRED_SERVER = "spec" + "_mcp"


def test_p11_deleted_paths_and_retained_mcps():
    tools = ROOT / "harness/tools"
    for path in [tools / "mcp", tools / "plugins"] + [
        tools / name for name in ("submit", RETIRED_SERVER, "lca_artifacts")
    ] + [
        ROOT / "harness/tools/shared/lca_artifacts", ROOT / "src/tests/t_harness/tools/submit",
        *(ROOT / f"harness/specs/lca-{kind}.yaml" for kind in ("bom", "mapping", "report")),
    ]:
        assert not path.exists(), path
    for name in ("bom_claims_check", "pcfbench_ecoinvent", "pcfbench_picklist_check", "lca_harness", "control_openlca"):
        assert (tools / name / "harness.yaml").is_file()
        assert (tools / name / ".mcp.json").is_file()
    packages = {p.parent.name for folder in ("harness/specs", "src/tests/fixtures/spec_roots/ext")
                for p in (ROOT / folder).glob("*/spec.yaml")}
    assert packages == {"lca-bom", "lca-mapping", "lca-report", "orchestrate", "exec-handoff",
                        "review-verdict", "literature-search", "calc-result"}


def test_p11_no_legacy_symbols_on_core_types(monkeypatch):
    assert not any(hasattr(Node, name) for name in ("kind", "role", "primary", "is_primary"))
    assert "applies_to" not in Rule.model_fields
    assert "feedback" not in NodeState.__annotations__
    assert not hasattr(layout, "SUBMIT_TOOL")
    assert not hasattr(node_graph, "review_claims_gate_errors")
    assert HISTORICAL_SUBMIT_TOOL_IDS == {LEGACY_SUBMIT_TOOL_ID, PRIOR_WORK_SUBMIT_TOOL_ID}
    assert PRIOR_WORK_SUBMIT_TOOL_ID == f"mcp__{PRIOR_WORK_SERVER}__submit"
    monkeypatch.delenv(layout.WORK_SERVER_ENV, raising=False)
    for old_value in ("legacy_submit", PRIOR_WORK_SERVER):
        monkeypatch.setenv(LEGACY_WORK_SERVER_ENV, old_value)
        with pytest.raises(ValueError):
            layout.work_server()
    monkeypatch.setenv(layout.WORK_SERVER_ENV, layout.WORK_SERVER)
    assert layout.work_server() == layout.WORK_SERVER
    monkeypatch.setenv(layout.WORK_SERVER_ENV, "legacy_submit")
    with pytest.raises(ValueError):
        layout.work_server()


def test_p11_active_repo_grep_clean():
    roots = ["harness", ".benchmark", "src/backend", "src/pi-runtime/src", "src/frontend/web", "src/scripts",
             *(str(p.relative_to(ROOT)) for p in (ROOT / "src/tests").glob("t_*") if p.is_dir()),
             "docs/architecture", ".agents/skills", "docs/guide", "docs/specs"]
    result = subprocess.run(["rg", "--hidden", "-lF", "--glob", "!src/backend/workflow/historical_submit_audit.py",
                             "-e", LEGACY_SUBMIT_TOOL_ID, "-e", LEGACY_SUBMIT_KIND_ENV, "-e", RETIRED_SERVER,
                             "-e", PRIOR_WORK_SERVER, "-e", PRIOR_WORK_SUBMIT_TOOL_ID,
                             "--", *roots], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 1, result.stdout + result.stderr


def test_p11_direct_host_blocks_and_re_review_roundtrip(wf_root):
    ws = wf_root / "workspace"
    ref = spec_ref("paragraph")
    issue = ISSUES[0]["problem"]
    for agents in (("executor", "reviewer"), ("orchestrator", "executor", "reviewer")):
        name = f"feedback-{len(agents)}"
        path = f"{name}/text.md"
        make_node(wf_root, name, agents={agent: agent for agent in agents}, produces=[{"spec": ref, "path": path}])
        node = load_node(wf_root, node_ref(name))
        driver = FakeDriver({
            (name, "reviewer"): ["reject", "approve"],
            (name, "orchestrator"): [{"status": route, "summary": "dispatch"} for route in
                                     ["assign_executor", "assign_reviewer"] * 2] +
                                    [{"status": "done", "summary": "complete", "artifacts": [path]}],
        })
        ctx = NodeContext(ws, name, driver, Injector(wf_root, workspace=ws), {ref: load_spec(wf_root, ref)},
                          EventLog(ws, node=name), lambda _: [], repo_root=wf_root)
        assert NodeGraph(node, ctx).run().kind == "passed"
        for role, tag in (("executor", "rework"), ("reviewer", "re_review")):
            req, = [r for r in driver.reqs if r.agent == role and r.attempt == 2]
            assert issue in req.prompt.split(f"<{tag}>", 1)[1].split(f"</{tag}>", 1)[0]
        if "orchestrator" in agents:
            assert any("<rework>" in r.prompt and issue in r.prompt for r in driver.reqs if r.agent == "orchestrator")
            assert issue not in driver.reqs[-1].prompt
        closed = [e for e in ctx.events.read() if e["kind"] == "host_blocks_closed" and e["node"] == name]
        assert len(closed) == 1 and len(closed[0]["ids"]) == len(agents) - 1
