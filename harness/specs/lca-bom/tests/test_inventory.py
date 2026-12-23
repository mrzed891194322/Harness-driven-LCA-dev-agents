import json

import pytest

from tests.t_harness.spec_runtime.lca_gate import Stage, project  # noqa: F401


@pytest.mark.parametrize("mutation,code", [
    ("duplicate", "bom_duplicate_item_id"),
    ("quantity", "bom_extracted_incomplete"),
    ("unit", "bom_extracted_incomplete"),
    ("gap", "bom_gap_missing"),
    ("zero", "bom_quantity_class"),
    ("scenario", "bom_scenario_items"),
    ("ledger", "bom_ledger_missing"),
])
def test_inventory_blockers(project, mutation, code):
    stage = Stage(project, "lca-bom")
    doc = json.loads(stage.paths["bom_json"].read_bytes())
    item = doc["items"][0]
    if mutation == "duplicate":
        doc["items"].append(item)
    elif mutation in ("quantity", "unit"):
        item[mutation] = None
    elif mutation == "gap":
        item.update(quantity=None, extraction_status="partial")
    elif mutation == "zero":
        item["source_trace"] = {"completeness_class": "known_zero"}
    elif mutation == "scenario":
        doc["scenarios"][0]["item_ids"] = ["missing"]
    elif mutation == "ledger":
        stage.paths["bom_md"].write_text("B10")
    stage.save("bom_json", doc)
    gate = stage.gate()
    assert not gate["accepted"] and code in {f["code"] for f in gate["findings"]}, gate


def test_known_zero_is_not_a_gap(project):
    stage = Stage(project, "lca-bom")
    doc = json.loads(stage.paths["bom_json"].read_bytes())
    doc["items"][0].update(quantity=0, source_trace={"completeness_class": "known_zero"})
    stage.save("bom_json", doc)
    assert stage.gate()["accepted"]
