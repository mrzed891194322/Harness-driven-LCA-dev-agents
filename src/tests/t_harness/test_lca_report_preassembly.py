"""Tests for switchable programmatic pre-assembly and diagnostic delivery in lca-report (Exp 3)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.workflow.config import load_spec, load_workflow
from backend.workflow.inject import Injector
from harness.tools.harness_control.tools.scaffold import scaffold
from harness.tools.shared.spec_runtime.product import check_product
from harness.tools.shared.spec_runtime.report_preassembly import (
    ENV_REPORT_MODE,
    get_report_mode,
    preassemble_lca_report,
)

REPO = Path(__file__).resolve().parents[3]
PILOT_RUNS = REPO / ".local" / "direction-b-pilot-v0.1" / "runs"
TARGET_ERROR_CODES = {
    "provenance_pointer_invalid",
    "comparison_math_mismatch",
    "section_structure_violation",
    "dangling_comparison_ref",
    "dangling_evidence_ref",
}


def _make_synthetic_workspace(tmp_path: Path, *, broken_graph: bool = False, bad_comparison_math: bool = False) -> Path:
    ws = tmp_path / "ws"
    art = ws / "artifacts"
    raw_dir = art / "report" / "raw"
    raw_dir.mkdir(parents=True)
    (art / "bom").mkdir(parents=True)
    (art / "mapping").mkdir(parents=True)
    (ws / "input" / "plan").mkdir(parents=True)
    (ws / "input" / "knowledge").mkdir(parents=True)

    (ws / "input" / "plan" / "main_plan.yaml").write_text(
        "kind: lca_execution_plan\n"
        "version: 2\n"
        "items:\n"
        "- title: 工作任务\n"
        "  content: SYNTH 合成测试案例\n"
        "- title: 功能单位与范围\n"
        "  content: 1 kg 合成产品。摇篮到大门。\n"
        "- title: 建模与结果\n"
        "  content: 完成主情景与对照情景计算。\n",
        encoding="utf-8",
    )
    (art / "bom" / "bom.json").write_text(
        json.dumps({"items": [{"item_id": "MAT_A", "name": "Material A", "quantity": 1.0, "unit": "kg"}]}),
        encoding="utf-8",
    )
    (art / "mapping" / "mapping.json").write_text(
        json.dumps({"items": [{"item_id": "MAT_A", "flow_name": "Material A"}]}),
        encoding="utf-8",
    )

    method_uuid = "61966689-76aa-4b3b-94f1-81989199433f"
    ps_base = "11111111-1111-4111-8111-111111111111"
    ps_alt = "22222222-2222-4222-8222-222222222222"

    for ps_id, cc_val, wu_val in ((ps_base, 100.0, 10.0), (ps_alt, 75.0, 8.0)):
        raw_doc = {
            "status": "success",
            "resource_released": True,
            "product_system": {"id": ps_id, "name": f"PS {ps_id}"},
            "impact_method": {"id": method_uuid, "name": "ReCiPe 2016 v1.03, midpoint (H)"},
            "calculation_setup": {"amount": 1.0},
            "impact_categories": [
                {"name": "Climate change", "amount": cc_val, "unit": "kg CO2-Eq"},
                {"name": "Water use", "amount": wu_val, "unit": "m3"},
            ],
        }
        (raw_dir / f"{ps_id}__{method_uuid}.json").write_text(json.dumps(raw_doc), encoding="utf-8")

    calc_plan = {
        "calculations": [
            {
                "id": "SYNTH-base",
                "case": "SYNTH",
                "scenario": "base",
                "product_system": ps_base,
                "impact_method": method_uuid,
                "amount": 1.0,
                "source_trace": {"based_on_mapping_items": ["MAT_A"], "model_graph_checked": True},
            },
            {
                "id": "SYNTH-alt",
                "case": "SYNTH",
                "scenario": "alt",
                "product_system": ps_alt,
                "impact_method": method_uuid,
                "amount": 1.0,
                "source_trace": {"based_on_mapping_items": ["MAT_A"], "model_graph_checked": True},
            },
        ]
    }
    (art / "report" / "calculation-plan.json").write_text(json.dumps(calc_plan), encoding="utf-8")

    if bad_comparison_math:
        bad_results = {
            "method": {"name": "ReCiPe 2016 v1.03, midpoint (H)", "uuid": method_uuid},
            "functional_unit": "1 kg 合成产品",
            "results": [
                {
                    "case": "SYNTH",
                    "scenario": "base",
                    "product_system": ps_base,
                    "amount": 1.0,
                    "raw": f"raw/{ps_base}__{method_uuid}.json",
                    "impacts": {
                        "Climate change": {"value": 100.0, "unit": "kg CO2-Eq"},
                        "Water use": {"value": 10.0, "unit": "m3"},
                    },
                },
                {
                    "case": "SYNTH",
                    "scenario": "alt",
                    "product_system": ps_alt,
                    "amount": 1.0,
                    "raw": f"raw/{ps_alt}__{method_uuid}.json",
                    "impacts": {
                        "Climate change": {"value": 75.0, "unit": "kg CO2-Eq"},
                        "Water use": {"value": 8.0, "unit": "m3"},
                    },
                },
            ],
            "comparisons": [
                {
                    "id": "SYNTH_base_vs_alt__climate_change",
                    "base": {"case": "SYNTH", "scenario": "base"},
                    "other": {"case": "SYNTH", "scenario": "alt"},
                    "category": "Climate change",
                    "delta": 999.99,  # intentionally wrong
                    "rel_pct": -12.34,  # intentionally wrong
                }
            ],
        }
        (art / "report" / "results.json").write_text(json.dumps(bad_results), encoding="utf-8")

    if broken_graph:
        writer_dir = ws / "runs" / "full-lca" / "lca-report" / "writer"
        writer_dir.mkdir(parents=True)
        (writer_dir / "tool_readback.json").write_text(
            json.dumps(
                {
                    "model_graph_check": {
                        "request": {"product_system": ps_base},
                        "response": {
                            "status": "broken",
                            "broken_links": [],
                            "disconnected_nodes": [],
                            "missing_expected_nodes": ["33333333-3333-4333-8333-333333333333"],
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
    return ws


def test_get_report_mode_switching(monkeypatch):
    monkeypatch.delenv(ENV_REPORT_MODE, raising=False)
    assert get_report_mode() == "free"
    monkeypatch.setenv(ENV_REPORT_MODE, "free")
    assert get_report_mode() == "free"
    monkeypatch.setenv(ENV_REPORT_MODE, "programmatic")
    assert get_report_mode() == "programmatic"
    monkeypatch.setenv(ENV_REPORT_MODE, "structured")
    assert get_report_mode() == "programmatic"
    assert get_report_mode("free") == "free"
    with pytest.raises(ValueError):
        get_report_mode("unknown-mode")


def test_synthetic_preassembly_fixes_comparison_math_and_passes_spec_validate(tmp_path):
    ws = _make_synthetic_workspace(tmp_path, broken_graph=False, bad_comparison_math=True)
    res = preassemble_lca_report(repo_root=REPO, workspace=ws, render_md=True, validate=True)

    assert res.validated_ok is True
    assert res.diagnostic_mode is False
    assert res.blockers == []
    assert res.comparisons_recomputed >= 1
    assert res.validation_findings == []

    results = json.loads(res.results_json_path.read_text(encoding="utf-8"))
    comp = results["comparisons"][0]
    assert comp["delta"] == pytest.approx(-25.0)
    assert comp["rel_pct"] == pytest.approx(-25.0)


def test_synthetic_diagnostic_delivery_and_normal_validation_preserved(tmp_path):
    ws = _make_synthetic_workspace(tmp_path, broken_graph=True)
    res = preassemble_lca_report(repo_root=REPO, workspace=ws, render_md=True, validate=True)

    assert res.validated_ok is True
    assert res.diagnostic_mode is True
    assert len(res.blockers) == 1
    assert res.blockers[0].category == "model_graph_broken"
    assert res.validation_findings == []

    report = json.loads(res.report_json_path.read_text(encoding="utf-8"))
    assert report["meta"]["delivery_mode"] == "diagnostic"
    assert len(report["meta"]["diagnostic_blockers"]) == 1
    assert "诊断阻断项" in report["limitations_and_uncertainty"]

    # Non-diagnostic report with partial required requirement must still warn
    report["meta"]["delivery_mode"] = "standard"
    report["meta"].pop("diagnostic_blockers", None)
    res.report_json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # Re-render so render_consistency passes and requirements_coverage runs
    from harness.tools.shared.spec_runtime.report_preassembly import render_report_md

    calc_plan = json.loads((ws / "artifacts/report/calculation-plan.json").read_text(encoding="utf-8"))
    results = json.loads(res.results_json_path.read_text(encoding="utf-8"))
    res.report_md_path.write_text(
        render_report_md(repo_root=REPO, report_json=report, results=results, calc_plan=calc_plan),
        encoding="utf-8",
    )
    spec = load_spec(REPO, "lca-report")
    gate = check_product(
        REPO,
        spec,
        outputs={
            "report_json": res.report_json_path,
            "report_md": res.report_md_path,
            "calc_plan": ws / "artifacts/report/calculation-plan.json",
            "results": res.results_json_path,
            "raw_dir": ws / "artifacts/report/raw",
        },
        inputs={
            "bom_json": ws / "artifacts/bom/bom.json",
            "mapping_json": ws / "artifacts/mapping/mapping.json",
        },
        workspace=ws,
        repo_root=REPO,
        checks=True,
    )
    assert any(f.code == "requirements_coverage" for f in gate.items)


@pytest.mark.parametrize(
    ("case_name", "expect_diagnostic", "expect_relocated"),
    [
        ("BIO1", True, []),
        ("ETC250", False, ["tool_readback.json"]),
    ],
)
def test_archived_pilot_runs_pass_spec_validate(tmp_path, case_name, expect_diagnostic, expect_relocated):
    src = PILOT_RUNS / case_name
    if not src.is_dir():
        pytest.skip(f"Archived pilot run not found: {src}")

    ws = tmp_path / case_name
    shutil.copytree(src, ws)
    res = preassemble_lca_report(repo_root=REPO, workspace=ws, render_md=True, validate=True)

    assert res.validated_ok is True
    assert res.diagnostic_mode is expect_diagnostic
    assert res.relocated_raw_files == expect_relocated

    findings = res.validation_findings or []
    found_codes = {f["code"] for f in findings}
    assert found_codes.isdisjoint(TARGET_ERROR_CODES), f"Unexpected target errors: {found_codes & TARGET_ERROR_CODES}"
    assert findings == []

    report = json.loads(res.report_json_path.read_text(encoding="utf-8"))
    if expect_diagnostic:
        assert report["meta"]["delivery_mode"] == "diagnostic"
        assert any("b10e0200-0020-4000-8000-000000000020" in b["target"] for b in report["meta"]["diagnostic_blockers"])
    else:
        assert report["meta"]["delivery_mode"] == "standard"
        assert "diagnostic_blockers" not in report["meta"]


def test_injector_and_scaffold_mode_switch(tmp_path, monkeypatch):
    ws = _make_synthetic_workspace(tmp_path, broken_graph=False)
    _wf, nodes = load_workflow(REPO, "full-lca")
    node = next(n for n in nodes if n.id == "lca-report")
    inj = Injector(REPO, workspace=ws)

    # Free mode (default): no <report_mode> injected
    monkeypatch.delenv(ENV_REPORT_MODE, raising=False)
    free_prompt = inj(node, "writer", 1, None, {})
    assert "<report_mode>" not in free_prompt

    # Programmatic mode: <report_mode> injected
    monkeypatch.setenv(ENV_REPORT_MODE, "programmatic")
    prog_prompt = inj(node, "writer", 1, None, {})
    assert "<report_mode>" in prog_prompt
    assert "LCA_REPORT_MODE=programmatic" in prog_prompt

    # Test spec_scaffold in both modes
    art = ws / "artifacts"
    slot_paths = {
        "report_json": str(art / "report/lca_report.json"),
        "report_md": str(art / "report/lca_report.md"),
        "calc_plan": str(art / "report/calculation-plan.json"),
        "results": str(art / "report/results.json"),
        "raw_dir": str(art / "report/raw"),
    }
    env = {
        "WORKFLOW_REPO_ROOT": str(REPO),
        "WORKFLOW_WORKSPACE": str(ws),
        "WORKFLOW_READ_PATHS": json.dumps([str(ws)]),
        "WORKFLOW_WRITE_PATHS": json.dumps([str(art / "report")]),
    }
    work = SimpleNamespace(
        root=REPO,
        context={
            "for_spec": "lca-report",
            "own_slots": ["report_json", "report_md", "calc_plan", "results", "raw_dir"],
            "slot_paths": slot_paths,
            "workspace": str(ws),
            "rev": 0,
            "run_id": "test-run",
        },
        guard=SimpleNamespace(write_target=lambda p: Path(p)),
    )

    # Free mode writes empty skeleton
    monkeypatch.setenv(ENV_REPORT_MODE, "free")
    out_free = scaffold(work, "report_json")
    assert out_free == {"path": str(art / "report/lca_report.json")}
    free_doc = json.loads((art / "report/lca_report.json").read_text(encoding="utf-8"))
    assert free_doc["provenance"] == []
    assert free_doc["evidence"] == []

    # Programmatic mode pre-assembles full report + md
    (art / "report/lca_report.json").unlink()
    monkeypatch.setenv(ENV_REPORT_MODE, "programmatic")
    out_prog = scaffold(work, "report_json")
    assert out_prog["mode"] == "programmatic"
    assert (art / "report/lca_report.md").is_file()
    prog_doc = json.loads((art / "report/lca_report.json").read_text(encoding="utf-8"))
    assert len(prog_doc["provenance"]) > 0
    assert len(prog_doc["evidence"]) > 0


def test_cli_entrypoint(tmp_path):
    ws = _make_synthetic_workspace(tmp_path, broken_graph=False)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "harness.tools.shared.spec_runtime.report_preassembly",
            "--workspace",
            str(ws),
            "--repo-root",
            str(REPO),
            "--validate",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["mode"] == "programmatic"
    assert payload["validated_ok"] is True

    proc_free = subprocess.run(
        [
            sys.executable,
            "-m",
            "harness.tools.shared.spec_runtime.report_preassembly",
            "--workspace",
            str(ws),
            "--mode",
            "free",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc_free.stdout)["skipped"] is True
