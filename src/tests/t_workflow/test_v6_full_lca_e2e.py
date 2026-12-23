"""harness-arch-v6 §10.5: full-lca end to end with the real packages, real product gates and real harness_control."""
from __future__ import annotations

import json

from backend.workflow.config import load_workflow
from backend.workflow.inject import Injector
from backend.workflow.runner import Runner
from tests.t_workflow.fake_driver import FakeDriver
from tests.t_workflow.lca_content import lca_content

PLAN = "# 计划\n- 产品：示例\n"


def _run(root, script=None):
    wf, nodes = load_workflow(root, "full-lca")
    d = FakeDriver(root, script, content=lca_content(root))
    out = Runner(root, wf, nodes, d, prompt_builder=Injector(root)).run(plans={wf.plan_file: PLAN})
    return out, d


def test_full_lca_completes_through_all_nodes(lca_root):
    out, d = _run(lca_root)
    assert out == "completed", json.loads((lca_root / "workspace/runs/_run/manifest.json").read_text())
    nodes = []
    for n, _, _ in d.calls:
        if not nodes or nodes[-1] != n:
            nodes.append(n)
    assert nodes == ["lca-bom", "lca-mapping", "lca-analysis", "lca-report"]
    for node in nodes:
        st = json.loads((lca_root / f"workspace/runs/full-lca/{node}/status.json").read_text(encoding="utf-8"))
        assert st["status"] == "passed" and st["workflow"] == "full-lca"
        assert list((lca_root / f"workspace/runs/full-lca/{node}/messages").glob("*.json"))
    art = lca_root / "workspace/artifacts"
    assert (art / "bom/bom.json").is_file() and (art / "mapping/mapping.json").is_file()
    assert (art / "mapping/LCI").is_dir()


def test_full_lca_every_agent_sees_only_its_own_runs_dir(lca_root):
    _, d = _run(lca_root)
    for req, spec in zip(d.reqs, d.specs):
        pol = spec.permission_policy
        own = f"runs/{req.node.run_path}/{req.agent}/**"
        assert not any(g.endswith(f"runs/{req.node.run_path}/**") for g in pol.allowed_read_globs)
        if req.node.is_writer(req.agent):
            assert any(g.endswith(own) for g in pol.allowed_write_globs)
        else:
            assert pol.allowed_write_globs == []

    assert all(PLAN.strip() in prompt for prompt in d.prompts)


def test_standard_workflow_permissions_and_validation(lca_root):
    from backend.workflow.pi_driver import mcp_permission_tools
    from backend.workflow.checks import product_gate
    from backend.workflow import revisions

    out, _ = _run(lca_root)
    assert out == "completed"
    ws = lca_root / "workspace"
    art = ws / "artifacts"
    wf, nodes = load_workflow(lca_root, "full-lca")
    assert wf.plan_file == "main_plan.md"
    assert (ws / "input/plan/main_plan.md").read_text() == PLAN
    _, mapping, analysis, report = nodes
    def tools(node, role):
        return {x.split("__")[-1] for x in mcp_permission_tools(lca_root, node, role)}
    assert "import_lci" in tools(mapping, "mapper")
    assert "calculate_product_system" not in tools(mapping, "mapper")
    assert "import_lci" not in tools(analysis, "writer")
    assert "calculate_product_system" in tools(analysis, "writer")
    assert not tools(report, "writer")
    assert set(report.produces.slots) == {"report_json", "report_md"}
    assert all(not tools(n, "reviewer") & {"import_lci", "calculate_product_system"} for n in nodes)
    host = Runner(lca_root, wf, nodes, FakeDriver(lca_root))
    validation = art / "mapping/model-validation.json"
    data = json.loads(validation.read_text())
    data["systems"][0]["amount"] = 2
    validation.write_text(json.dumps(data))
    gate = product_gate(lca_root, ws, analysis, host._inputs(analysis))
    assert any(f.code == "model_amount" and f.severity == "block" for f in gate.items)
    revisions.clear(art, report, 0)
    for name in ["raw/a.json", "analysis.json", "results.json", "calculation-plan.json"]:
        assert (art / "report" / name).is_file()
    assert not (art / "report/lca_report.json").exists()


def test_report_redo_uses_new_analysis_and_preserves_raw(lca_root):
    out, driver = _run(lca_root, {("lca-report", "orchestrator"): [("redo", "lca-analysis")]})
    assert out == "completed", driver.replies[-3:]
    calls = [n for n, role, _ in driver.calls if role == "orchestrator"]
    assert "lca-analysis@rev1" in calls and calls[-1] == "lca-report@rev1"
    folder = lca_root / "workspace/artifacts/report"
    assert (folder / "raw/a.json").is_file() and (folder / "raw.rev1/a.json").is_file()
    text = (folder / "lca_report.rev1.md").read_text()
    assert "raw.rev1/a.json" in text and "raw/a.json" not in text


def test_render_and_programmatic_scaffold_use_read_only_approved_inputs(lca_root, monkeypatch):
    from types import SimpleNamespace

    from backend.workflow import revisions
    from backend.workflow.checks import product_gate, slot_paths
    from harness.tools.harness_control.tools.render import render
    from harness.tools.harness_control.tools.scaffold import scaffold

    assert _run(lca_root)[0] == "completed"
    ws = lca_root / "workspace"
    art = ws / "artifacts"
    wf, nodes = load_workflow(lca_root, "full-lca")
    report = nodes[-1]
    host = Runner(lca_root, wf, nodes, FakeDriver(lca_root))
    inputs = host._inputs(report)
    paths = slot_paths(ws, report)
    context = {"for_spec": "lca-report", "workspace": str(ws), "own_slots": list(paths),
               "slot_paths": {k: str(v) for k, v in paths.items()},
               "inputs": {k: str(v) for k, v in inputs.items()}}
    guard = SimpleNamespace(repo=lca_root, can_read=lambda _: True, write_target=lambda p: p)
    work = SimpleNamespace(root=lca_root, context=context, guard=guard, env={})

    def upstream():
        return {f: f.read_bytes() for f in art.rglob("*") if f.is_file() and f not in paths.values()}

    before = upstream()
    original = paths["report_md"].read_bytes()
    render(work, "report_md")
    assert paths["report_md"].read_bytes() == original
    assert "合成气候影响计算结果" in original.decode()
    revisions.clear(art, report, 0)
    monkeypatch.setenv("LCA_REPORT_MODE", "programmatic")
    scaffold(work, "report_json")
    render(work, "report_md")
    assert before == upstream()
    gate = product_gate(lca_root, ws, report, inputs)
    assert not gate.block_count, gate.items
    analysis = json.loads(inputs["analysis_json"].read_text())
    analysis["quality"]["uncertainty"] = "变更已审评价"
    inputs["analysis_json"].write_text(json.dumps(analysis))
    assert any(f.code == "render_stale" for f in product_gate(lca_root, ws, report, inputs).items)
