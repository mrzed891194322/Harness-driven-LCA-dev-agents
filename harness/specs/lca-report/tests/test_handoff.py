import json

import pytest

from tests.t_harness.spec_runtime.lca_gate import Stage, project  # noqa: F401


@pytest.mark.parametrize("mutation,code", [
    ("reference_flow_id", "report_alignment"),
    ("unit", "report_alignment"),
    ("amount", "report_alignment"),
    ("scenario", "report_case_coverage"),
    ("item_ids", "report_scenario_items"),
    ("impact_method", "report_method"),
    ("functional_unit", "report_functional_unit"),
    ("provenance", "report_incomplete"),
    ("results_commentary", "report_commentary"),
    ("status", "report_requirement_missing"),
    ("version", "report_stale_evidence"),
    ("manual", "render_mismatch"),
    ("missing", "report_input_missing"),
])
def test_report_does_not_change_calculation_basis(project, mutation, code):
    stage = Stage(project, "lca-report")
    doc = json.loads(stage.paths["report_json"].read_bytes())
    if mutation in ("impact_method", "functional_unit"):
        doc["goal_scope"][mutation] = "other"
    elif mutation in ("provenance", "results_commentary"):
        doc[mutation] = []
    elif mutation == "status":
        doc["requirements_traceability"][0]["status"] = "partial"
    elif mutation == "version":
        path = stage.folder / "raw.rev1/a.json"
        path.parent.mkdir()
        path.write_bytes((stage.folder / "raw/a.json").read_bytes())
        doc["evidence"][0]["path"] = "report/raw.rev1/a.json"
    elif mutation not in ("manual", "missing"):
        doc["functional_unit_alignment"][0][mutation] = {"item_ids": [], "amount": 2}.get(mutation, "wrong")
    stage.save("report_json", doc)
    stage.render()
    if mutation == "manual":
        stage.paths["report_md"].write_text("edited")
    gate = stage.gate({"validation_json": None} if mutation == "missing" else {})
    assert not gate["accepted"] and code in {f["code"] for f in gate["findings"]}, gate
