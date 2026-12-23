import json

import pytest

from tests.t_harness.spec_runtime.lca_gate import Stage, project  # noqa: F401


@pytest.mark.parametrize(
    "case,code",
    [
        ("legacy", None),
        ("valid", None),
        ("latest_bom", None),
        ("uuid_only", None),
        ("path_only", None),
        ("inferred", None),
        ("self_built", None),
        ("bom", "mapping_bom_ref_missing"),
        ("candidate", "mapping_selection_not_in_candidates"),
        ("file", "mapping_lci_file_or_uuid_mismatch"),
        ("uuid", "mapping_lci_file_or_uuid_mismatch"),
        ("previous_lci", "mapping_lci_file_or_uuid_mismatch"),
        ("traversal", "mapping_lci_file_or_uuid_mismatch"),
        ("doi", "mapping_unverified_citation"),
        ("bad_schema", "schema_validation"),
    ],
)
def test_mapping_source_trace(project, case, code):
    bom = project / "workspace/artifacts/bom/bom.json"
    bom.parent.mkdir(parents=True)
    if case == "latest_bom":
        bom = bom.with_name("bom.rev3.json")
    bom.write_text('{"items":[{"item_id":"B1"}]}')
    stage = Stage(project, "lca-mapping", rev=2)
    folder, fixture = stage.folder, stage.fixture
    source = project / "workspace/input/bom/factor.txt"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("出处 10.1234/fixture")
    if case != "legacy":
        example = "invalid" if case == "bad_schema" else "valid"
        doc = json.loads((fixture.parent / f"source_trace/{example}/mapping.json").read_bytes())
        row = doc["items"][0]
        trace = row["source_trace"]
        if case == "uuid_only":
            del trace["dataset"]["lci_path"]
            del trace["based_on_candidate"]
        if case == "path_only":
            del trace["dataset"]["uuid"]
        if case in ("inferred", "self_built"):
            row["selection_reason"] = "自建前景过程" if case == "self_built" else "经验推断"
            row["candidates"] = []
            row["provider_id"] = row["provider_name"] = None
            if case == "inferred":
                trace["data_nature"] = "inferred"
        if case == "bom":
            trace["based_on_bom_items"] = ["absent"]
        if case == "candidate":
            trace["based_on_candidate"] = "missing"
        if case == "file":
            trace["dataset"]["lci_path"] = "processes/missing.json"
        if case == "uuid":
            trace["dataset"]["uuid"] = "other"
        if case == "previous_lci":
            old = folder / "LCI/processes/previous.json"
            old.parent.mkdir(parents=True)
            old.write_text('{"@id":"previous"}')
            trace["dataset"] = {"uuid": "previous"}
        if case == "traversal":
            trace["dataset"]["lci_path"] = "../../bom/bom.json"
        if case == "doi":
            trace["citation"]["doi"] = "10.1234/absent"
        (folder / "mapping.rev2.json").write_text(json.dumps(doc))
    reply = stage.gate(inputs={"bom_json": bom})  # O3: refs read the rev path resolved for the input
    if case == "bad_schema":
        assert not reply["accepted"] and any(f["code"] == code for f in reply["findings"])
    else:
        assert reply["accepted"], reply
        assert [(f["severity"], f["code"]) for f in reply["warnings"]] == ([("warn", code)] if code else [])
