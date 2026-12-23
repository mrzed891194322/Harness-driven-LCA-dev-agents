import json

import pytest

from tests.t_harness.spec_runtime.lca_gate import Stage, project  # noqa: F401


@pytest.mark.parametrize("mutation,code", [
    ("product_system", "validation_systems"),
    ("reference_process", "validation_process"),
    ("reference_flow", "validation_flow"),
    ("scenario", "validation_scenarios"),
    ("broken_links_total", "schema_validation"),
    ("missing_expected_nodes_total", "schema_validation"),
    ("graph_id", "validation_graph"),
    ("expected", "validation_graph"),
    ("ledger", "lci_ledger_missing"),
    ("direction", "lci_reference_direction"),
    ("flow_id", "mapping_exchange_missing"),
    ("provider_id", "mapping_exchange_missing"),
    ("item_id", "mapping_bom_count_mismatch"),
    ("duplicate", "lci_entity_invalid"),
])
def test_model_and_bom_must_match_readback(project, mutation, code):
    bom = Stage(project, "lca-bom")
    stage = Stage(project, "lca-mapping")
    upstream = {"bom_json": bom.paths["bom_json"]}
    assert stage.gate(upstream)["accepted"]
    lci = stage.paths["lci_dir"]
    if mutation == "direction":
        path = lci / "processes/p1.json"
        doc = json.loads(path.read_bytes())
        doc["exchanges"][-1]["isInput"] = True
        path.write_text(json.dumps(doc))
    elif mutation == "ledger":
        (lci / "human_readable_mapping.md").unlink()
    elif mutation == "duplicate":
        (lci / "product_systems/copy.json").write_bytes((lci / "product_systems/ps-a.json").read_bytes())
    elif mutation in ("flow_id", "provider_id", "item_id"):
        doc = json.loads(stage.paths["mapping_json"].read_bytes())
        doc["items"][0][mutation] = "wrong"
        stage.save("mapping_json", doc)
    else:
        doc = json.loads(stage.paths["validation_json"].read_bytes())
        graph = doc["systems"][0]["graph"]
        if mutation.endswith("_total"):
            graph[mutation] = 1
        elif mutation == "graph_id":
            graph["product_system"]["id"] = "other-system"
        elif mutation == "expected":
            graph["expected_process_ids"] = ["other-process"]
        else:
            doc["systems"][0][mutation] = "wrong"
        stage.save("validation_json", doc)
    gate = stage.gate(upstream)
    assert not gate["accepted"] and code in {f["code"] for f in gate["findings"]}, gate
