import json

import pytest

from tests.t_harness.spec_runtime.test_lca_p9_packages import _prepare, _submit_once
from tests.t_harness.tools.lca_harness.test_matrix import project  # noqa: F401


@pytest.mark.parametrize(
    "case,code",
    [
        ("legacy", None),
        ("empty_trace", None),
        ("valid", None),
        ("zero", None),
        ("lines", "bom_source_location_unresolvable"),
        ("missing_path", "bom_source_location_unresolvable"),
        ("empty_locations", "bom_source_location_unresolvable"),
        ("self_ref", "bom_conversion_lineage_incomplete"),
        ("missing_ref", "bom_conversion_lineage_incomplete"),
        ("no_basis", "bom_conversion_lineage_incomplete"),
        ("unknown_doi", "bom_unverified_citation"),
        ("invalid_doi", "bom_unverified_citation"),
        ("bad_schema", "schema_validation"),
    ],
)
def test_bom_source_trace(project, monkeypatch, case, code):
    node, folder, fixture = _prepare(project, "bom")
    source = project / "harness/knowledge/inputs/meter.md"
    source.parent.mkdir(parents=True)
    source.write_text("批量 2 件\n2000 g，合成系数 10.1234/fixture\n")
    if case == "empty_trace":
        doc = json.loads((folder / "bom.json").read_bytes())
        doc["items"][0]["source_trace"] = {}
        (folder / "bom.json").write_text(json.dumps(doc))
    elif case != "legacy":
        example = "invalid" if case == "bad_schema" else "valid"
        doc = json.loads((fixture.parent / f"source_trace/{example}/bom.json").read_bytes())
        row = doc["items"][-1]
        trace = row["source_trace"]
        if case == "zero":
            trace.update(raw_basis={"raw_text_or_value": 0}, based_on_items=[], derivation_note="")
        if case == "lines":
            row["source_locations"] = ["harness/knowledge/inputs/meter.md#L1-L3"]
        if case == "missing_path":
            row["source_locations"] = ["harness/knowledge/inputs/missing.md#p3"]
        if case == "empty_locations":
            row["source_locations"] = []
        if case in ("self_ref", "missing_ref"):
            trace["based_on_items"] = ["B1" if case == "self_ref" else "absent"]
        if case == "no_basis":
            row["source_trace"] = {"data_nature": "converted"}
        if case in ("invalid_doi", "unknown_doi"):
            trace["citation"]["doi"] = "bad-format" if case == "invalid_doi" else "10.1234/absent"
        (folder / "bom.json").write_text(json.dumps(doc))
        (folder / "bom.md").write_text("\n".join(item["item_id"] for item in doc["items"]))
    reply = _submit_once(project, node, monkeypatch)
    if case == "bad_schema":
        assert not reply["accepted"] and any(f["code"] == code for f in reply["findings"])
    else:
        assert reply["accepted"], reply
        assert [(f["severity"], f["code"]) for f in reply["warnings"]] == ([("warn", code)] if code else [])
