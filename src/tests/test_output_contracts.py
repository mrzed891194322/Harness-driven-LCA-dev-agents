"""An additional node registers only a schema and configuration. Never contact an engine."""

from copy import deepcopy
from pathlib import Path

import pytest

from backend.lca import calculations, output_evidence
from backend.lca.contracts import check_shape, initial_draft
from backend.lca.control import Control
from backend.lca.definitions import Catalog, validate
from backend.lca.pi import business_bindings
from backend.lca.storage import Project, atomic_json

SCHEMA = {
    "type": "object",
    "required": ["scores"],
    "properties": {
        "type": {"const": "trial@1"},
        "scores": {"type": "array", "items": {"type": "object"}, "minItems": 1},
    },
    "x-lca-index": "/scores",
    "x-lca-id": "tag",
    "x-lca-draft": {"scores": []},
}


def make_control(tmp_path, schema=SCHEMA):
    p = Project(tmp_path, "extra")
    p.start("example", "r--0", initial_draft(schema))
    spec = dict(
        key="example",
        run_id="r",
        owner="r--0",
        schema=schema,
        checkpoint=False,
        metadata={"source_ids": ["original"]},
        delivery={"by": "left"},
        agents={
            "left": {
                "controls": [
                    "read",
                    "edit",
                    "validate",
                    "review",
                    "read_receipt",
                    "deliver",
                ]
            }
        },
    )
    return Control(p, spec, "left", tmp_path)


def test_index_and_review_without_inventory(tmp_path):
    c = make_control(tmp_path)
    row = {"tag": "hotspot", "ref": "original#L2"}
    assert initial_draft(SCHEMA) == {"type": "trial@1", "scores": []}
    assert c.call("read", index=True)["item_ids"] == []
    assert c.call("edit", changes=[dict(op="add", path="/scores/-", value=row)])["ok"]
    assert c.call("read", index=True)["item_ids"] == ["hotspot"]
    assert c.call("read", item_ids=["hotspot"])["items"] == [row]
    assert c.call("review", verdict="checked", note="核实完成", item_ids=["hotspot"])[
        "ok"
    ]
    assert c.call("deliver")["receipt"]["changes"]["added"] == ["hotspot"]
    assert validate(dict(scores=[row, row]), SCHEMA)[0]["code"] == "index"
    assert initial_draft(SCHEMA)["scores"] == []


@pytest.mark.parametrize(
    "bad",
    [
        {"ref": "absent#L1"},
        {"ref": "notes#1"},
        {"calculation_id": "calc_" + "0" * 24},
        {"provider_receipt_id": "provider_" + "0" * 24},
        {"system_receipt_id": "system_" + "0" * 24},
        {"calculation_id": "../elsewhere"},
    ],
)
def test_fabricated_references_cannot_pass_a_new_type(tmp_path, bad):
    c = make_control(tmp_path)
    c.call("read")
    assert c.call(
        "edit", changes=[dict(op="add", path="/scores/-", value=dict(tag="x", **bad))]
    )["ok"]
    assert not c.call("validate")["valid"]
    assert not c.call("deliver")["accepted"]
    assert c.project.history("example") == []
    assert c.call("read", index=True)["item_ids"] == ["x"]


def test_receipt_foreign_run_and_changed_value(tmp_path):
    c = make_control(tmp_path)
    rid = "calc_" + "8" * 24
    record = dict(
        ok=True,
        calculation_id=rid,
        formula="a*2",
        inputs=[dict(name="a", ref="original#1", quantity=2, unit="kg")],
        quantity=4,
        unit="kg",
        exact="4",
    )

    def stage(run):
        atomic_json(calculations.directory(c.project, run) / (rid + ".json"), record)

    stage("other")
    row = {
        "tag": "a",
        "quantity": 4,
        "unit": "kg",
        "calculation": {k: record[k] for k in ("calculation_id", "inputs", "formula")},
    }
    c.call("read")
    c.call("edit", changes=[dict(op="add", path="/scores/-", value=row)])
    assert not c.call("validate")["valid"]
    stage("r")
    assert c.call("read", calculation_id=rid)["calculation"] == record
    assert c.call("validate")["valid"]
    for path, bad in [
        ("quantity", 9),
        ("unit", "L"),
        ("calculation/formula", "a*3"),
        ("calculation/inputs/0/quantity", 12),
    ]:
        assert c.call(
            "edit", changes=[dict(op="replace", path="/scores/0/" + path, value=bad)]
        )["ok"]
        assert not c.call("deliver")["accepted"]
        assert c.call(
            "edit", changes=[dict(op="replace", path="/scores/0", value=deepcopy(row))]
        )["ok"]
    assert c.call("deliver")["receipt"]["calculations"] == {rid: record}


def test_create_operation_requires_local_scope_and_mount(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    tool = "control_openlca.create_system"
    monkeypatch.delenv("HARNESS_CREATE_SYSTEM_PROCESS", raising=False)
    with pytest.raises(ValueError, match="参考过程"):
        business_bindings(root, [tool])
    uid = "32149211-a9bb-42a2-815a-81e727201661"
    monkeypatch.setenv("HARNESS_CREATE_SYSTEM_PROCESS", uid)
    assert (
        business_bindings(root, [tool])["control_openlca"]["env"][
            "HARNESS_CREATE_SYSTEM_PROCESS"
        ]
        == uid
    )
    assert not business_bindings(root, ["control_openlca.solve_system"])[
        "control_openlca"
    ]["env"].get("HARNESS_CREATE_SYSTEM_PROCESS")
    with pytest.raises(ValueError):
        business_bindings(root, ["control_openlca.import_lci"])


def test_invalid_shape_is_reported_before_launch():
    for overrides in [
        {"x-lca-index": "scores"},
        {"x-lca-draft": []},
        {"x-lca-id": " "},
        {"x-lca-index": "/~5"},
        {"x-lca-evidence": "yes"},
    ]:
        with pytest.raises(ValueError):
            check_shape(overrides)


def test_only_materialized_notes_are_accepted(tmp_path):
    p = Project(tmp_path, "extra")
    data = {"ref": "notes#1"}
    assert output_evidence.collect(p, "r", data, {}, {}, {})
    assert not output_evidence.collect(p, "r", data, {"has_notes": True}, {}, {})


def test_menu_order_is_configured_not_an_execution_chain():
    catalog = Catalog(Path(__file__).resolve().parents[2])
    workflows = catalog.public()["workflows"]
    assert [
        w["id"]
        for w in workflows
        if catalog.origins.get("nodes/" + w["id"]) == "builtin"
    ] == ["foreground", "model", "impact_analysis"]
    assert {"mapping", "system_lci"} <= catalog.nodes.keys()
    assert {"mapping", "system_lci"} <= catalog.schemas.keys()
    public = catalog.public()
    assert [n["id"] for n in public["nodes"]] == list(
        dict.fromkeys(w["target"] for w in workflows)
    )
    assert not ({"mapping", "system_lci"} & set(public["schemas"]))
    model = next(w for w in workflows if w["id"] == "model")
    fields = {f["id"]: f for f in model["fields"]}
    assert {k for k, v in fields.items() if v["required"]} == {
        "target",
        "boundary",
        "database",
    }
    assert "impact_method_id" in fields and "purpose" not in fields
    assert all(w["nodes"] == [w["target"]] and "inventory" not in w for w in workflows)
    catalog.nodes["impact_analysis"].order = -1
    assert catalog.public()["workflows"][0]["target"] == "impact_analysis"
