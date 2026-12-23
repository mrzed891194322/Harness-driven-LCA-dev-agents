"""Plan source is .local/plan; agents read workspace/input/plan (D23/D24). Temp dirs only."""
from pathlib import Path

import pytest

from backend.services.plan_form import plan_path
from backend.workflow.access import compute_scope
from backend.workflow.config import load_workflow
from backend.workflow.runner import Runner
from tests.t_workflow.fake_driver import FakeDriver


def _inside(path, globs):
    p = str(path)
    return any(p == g or (g.endswith("/**") and (p + "/").startswith(g[:-2])) for g in globs)


@pytest.fixture(params=["md", "yaml"])
def plan_extension(lca_root, request):
    """Check native Markdown and the previous YAML package declaration independently."""
    if request.param == "yaml":
        package = lca_root / "harness/workflows/full-lca/workflow.yaml"
        package.write_text(package.read_text().replace("main_plan.md", "main_plan.yaml"))
    return request.param


def test_gui_plan_saved_under_local_plan(lca_root, plan_extension):
    proj = lca_root
    if plan_extension == "yaml":
        assert plan_path(proj, workflow="full-lca") == proj / ".local/plan/main_plan.yaml"
    else:
        assert plan_path(proj, workflow="full-lca") == proj / ".local/plan/main_plan.md"
    assert plan_path(proj, workflow="revise-lca") == proj / ".local/plan/revise_plan.yaml"
    (proj / "workspace/input/knowledge").mkdir(parents=True, exist_ok=True)
    (proj / "workspace/input/knowledge/a.md").write_text("资料", encoding="utf-8")
    (proj / "workspace/input/plan").mkdir(parents=True, exist_ok=True)
    (proj / "workspace/input/plan/main_plan.yaml").write_text("计划", encoding="utf-8")
    wf, nodes = load_workflow(proj, "full-lca")
    for node in nodes:
        for role in node.all_agents:
            s = compute_scope(proj, node, role)
            assert _inside(proj / "workspace/input/knowledge/a.md", s.read_globs)
            assert _inside(proj / "workspace/input/plan/main_plan.yaml", s.read_globs)


def test_full_lca_start_clears_workspace(lca_root, plan_extension):
    proj = lca_root
    art = proj / "workspace/artifacts"
    for rel in ("plan/revise_plan.md", "bom/bom.rev1.json", "report/lca_report.rev2.md"):
        (art / rel).parent.mkdir(parents=True, exist_ok=True)
        (art / rel).write_text("old revise", encoding="utf-8")
    (proj / "workspace/input/old.txt").parent.mkdir(parents=True, exist_ok=True)
    (proj / "workspace/input/old.txt").write_text("old", encoding="utf-8")
    run = proj / "workspace/runs/_run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "revisions.json").write_text('{"bom/bom.json": 1}', encoding="utf-8")
    (run / "orchestrator.lock").write_text("", encoding="utf-8")
    plan_path(proj).write_text("# 计划\n", encoding="utf-8")
    wf, nodes = load_workflow(proj, "full-lca")
    Runner(proj, wf, nodes, FakeDriver(proj)).prepare_fresh({wf.plan_file: "# 计划\n"})
    assert not (art / "bom/bom.rev1.json").exists()
    assert not (proj / "workspace/input/old.txt").exists()
    if plan_extension == "yaml":
        assert (proj / "workspace/input/plan/main_plan.yaml").read_text(encoding="utf-8") == "# 计划\n"
    else:
        assert (proj / "workspace/input/plan/main_plan.md").read_text(encoding="utf-8") == "# 计划\n"
    assert not (run / "revisions.json").exists()
