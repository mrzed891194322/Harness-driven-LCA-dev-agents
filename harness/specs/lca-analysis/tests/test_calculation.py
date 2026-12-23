import json

import pytest

from tests.t_harness.spec_runtime.lca_gate import Stage, project  # noqa: F401


@pytest.mark.parametrize("mutation,code", [
    ("unit", "impact_value_mismatch"),
    ("value", "impact_value_mismatch"),
    ("raw_amount", "amount_mismatch"),
    ("model_amount", "model_amount"),
    ("release", "raw_not_released"),
    ("scenario", "model_coverage"),
    ("functional_unit", "functional_unit_mismatch"),
    ("evidence", "analysis_coverage"),
    ("quality", "schema_validation"),
    ("method", "raw_invalid"),
    ("comparison", "comparison_math_mismatch"),
    ("allocation", "calculation_setup_mismatch"),
    ("parameters", "calculation_setup_mismatch"),
    ("regionalized", "calculation_setup_mismatch"),
    ("costs", "calculation_setup_mismatch"),
    ("stale", "raw_ref_missing"),
    ("unused", "raw_invalid"),
    ("duplicate", "raw_reused"),
])
def test_calculation_handoff(project, mutation, code):
    upstream = Stage(project, "lca-bom").paths | Stage(project, "lca-mapping").paths
    stage = Stage(project, "lca-analysis")
    assert stage.gate(upstream)["accepted"]
    raw_path = stage.paths["raw_dir"] / "a.json"
    raw = json.loads(raw_path.read_bytes())
    results = json.loads(stage.paths["results"].read_bytes())
    analysis = json.loads(stage.paths["analysis_json"].read_bytes())
    row = results["results"][0]
    if mutation in ("unit", "value"):
        row["impacts"]["气候"][mutation] = "t" if mutation == "unit" else 2.51
    elif mutation == "raw_amount":
        raw["calculation_setup"]["amount"] = 3
    elif mutation == "model_amount":
        doc = json.loads(upstream["validation_json"].read_bytes())
        doc["systems"][0]["amount"] = 3
        upstream["validation_json"].write_text(json.dumps(doc))
    elif mutation == "release":
        raw["resource_released"] = False
    elif mutation == "scenario":
        row["scenario"] = "替代"
    elif mutation == "functional_unit":
        results["functional_unit"] = "两件"
    elif mutation == "evidence":
        analysis["cases"][0]["evidence"] = "raw/b.json"
    elif mutation == "quality":
        analysis["quality"]["consistency"] = " "
    elif mutation == "method":
        raw["impact_method"]["id"] = "wrong"
    elif mutation == "comparison":
        point = {"case": row["case"], "scenario": row["scenario"]}
        results["comparisons"] = [dict(id="c1", base=point, other=point, category="气候", delta=1, rel_pct=40)]
    elif mutation in ("parameters", "regionalized", "allocation", "costs"):
        calc = json.loads(stage.paths["calc_plan"].read_bytes())
        calc["calculations"][0][mutation] = {"parameters": {"T": 100}, "allocation": "physical"}.get(mutation, True)
        stage.save("calc_plan", calc)
    elif mutation == "stale":
        row["raw"] = "raw.rev1/a.json"
    elif mutation == "unused":
        (raw_path.parent / "extra.json").write_bytes(raw_path.read_bytes())
    elif mutation == "duplicate":
        results["results"].append(row)
    raw_path.write_text(json.dumps(raw))
    stage.save("results", results)
    stage.save("analysis_json", analysis)
    gate = stage.gate(upstream)
    assert not gate["accepted"] and code in {f["code"] for f in gate["findings"]}, gate


def test_two_scenarios_zero_baseline_and_revision_evidence(project):
    """Use a real rev1 calc + report handoff, including a zero LCIA baseline."""
    import shutil

    from backend.workflow import revisions
    from harness.tools.shared.spec_runtime.package import load_product_spec
    from harness.tools.shared.spec_runtime.product import check_product
    from harness.tools.shared.spec_runtime.render_check import load_renderer
    from tests.t_harness.spec_runtime.lca_gate import SLOTS

    bom = Stage(project, "lca-bom")
    mapping = Stage(project, "lca-mapping")
    study = json.loads(bom.paths["bom_json"].read_bytes())
    study["scenarios"].append(dict(study["scenarios"][0], scenario="备选"))
    bom.save("bom_json", study)
    assert bom.gate()["accepted"]
    models = json.loads(mapping.paths["validation_json"].read_bytes())
    system = models["systems"][0]
    models["systems"].append(dict(system, scenario="备选", product_system="ps-b",
                                  graph=dict(system["graph"], product_system={"id": "ps-b"})))
    mapping.save("validation_json", models)
    systems = mapping.paths["lci_dir"] / "product_systems"
    second = json.loads((systems / "ps-a.json").read_bytes())
    second["@id"] = "ps-b"
    (systems / "ps-b.json").write_text(json.dumps(second))
    assert mapping.gate(bom.paths)["accepted"]

    upstream = bom.paths | mapping.paths
    pkg = project / "harness/specs/lca-report/tests"
    shutil.copytree(pkg / "valid/rev1", bom.art / "report")
    calc = {s: bom.art / revisions.rev_path(p, 1) for s, p in SLOTS["lca-analysis"].items()}
    analysis = load_product_spec(project, "lca-analysis")
    def check_analysis():
        return check_product(project, analysis, outputs=calc, inputs=upstream, workspace=bom.ws)
    assert not check_analysis().block_count
    original = calc["results"].read_bytes()
    results = json.loads(original)
    results["comparisons"][0]["rel_pct"] = 0
    calc["results"].write_text(json.dumps(results))
    assert "comparison_math_mismatch" in {f.code for f in check_analysis().items}
    calc["results"].write_bytes(original)

    report = load_product_spec(project, "lca-report")
    render = load_renderer(project, report, "lca-report-md")
    outputs = {s: bom.art / revisions.rev_path(SLOTS["lca-report"][s], 1) for s in report.outputs}
    def check_report():
        refs = upstream | calc
        paths = refs | outputs
        data = {k: json.loads(paths[k].read_bytes()) for k in report.render["lca-report-md"]["inputs"]}
        outputs["report_md"].write_text(render(data))
        return check_product(project, report, outputs=outputs, inputs=refs, workspace=bom.ws)
    gate = check_report()
    assert not gate.block_count, gate.items
    assert outputs["report_md"].read_bytes() == (pkg / "render_golden/rev1.md").read_bytes()
    report_doc = json.loads(outputs["report_json"].read_bytes())
    report_doc["results_commentary"][1]["evidence"] = ["E1"]
    outputs["report_json"].write_text(json.dumps(report_doc))
    assert "report_case_evidence" in {f.code for f in check_report().items}
