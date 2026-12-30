"""Run-scoped adoption checks using arbitrary products, sources and units."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from mcp.types import TextContent

from backend.lca import calculations, mapping_receipts
from backend.lca.control import Control
from backend.lca.definitions import load_schema, validate
from backend.lca.pages import fits
from backend.lca.storage import Project, atomic_json
from harness.tools.calculation.main import call

SCHEMA = load_schema(
    Path(__file__).resolve().parents[2] / "harness/schemas/mapping.json"
)
RID = "provider_" + "a" * 24


def _selected():
    return dict(
        id="ink",
        flow="Ink concentrate",
        state="proxy",
        quantity=40,
        unit="kg",
        reason="generic regional supply",
        selected="plant",
        candidates=[dict(id="plant", name="factory", flow_id="color", unit="kg")],
        trace=[
            dict(
                origin="source",
                raw=dict(value=40, unit="kg"),
                ref="file#paragraph 2",
                actor="editor",
                fields=["quantity"],
            ),
            dict(origin="tool", ref=RID, actor="search", fields=["selected"]),
        ],
        adoption=dict(
            provider_receipt_id=RID,
            status="ready",
            basis="same",
            basis_reason="both wet mass",
            basis_quote="wet mass",
            boundary="clear",
            fulfillment="not_required",
            boundary_reason="gate to gate",
        ),
    )


@pytest.fixture
def sample(tmp_path, monkeypatch):
    project = Project(tmp_path, "demo", workspace=True)
    folder = calculations.directory(project, "run")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    record = dict(
        ok=True,
        provider_receipt_id=RID,
        process_id="plant",
        flow_id="color",
        unit="kg",
        flow_description="measured by wet mass",
        reference_amount=1,
        transport_inputs={"status": "none_detected"},
    )
    path = mapping_receipts.directory(project, "run") / (RID + ".json")
    atomic_json(path, record)
    spec = dict(
        schema=SCHEMA,
        metadata=dict(source_ids=["file"]),
        run_id="run",
        agents={"editor": {"write": ["mapping"], "contacts": []}},
        key="mapping",
        output="mapping",
        delivery={"by": "editor"},
        owner="owner",
        inputs={},
    )
    turn = tmp_path / "turn"
    turn.mkdir()
    control = Control(project, spec, "editor", turn)
    row = _selected()
    data = dict(
        type="mapping@4",
        id="output",
        context=dict(database_status="available"),
        coverage="complete",
        gaps=[],
        data=dict(items=[row]),
    )
    return control, data, row, path


def calc(q=40, factor=0.25):
    response = call(
        "evaluate",
        dict(
            expression="mass * fraction",
            unit="kg",
            inputs=[
                dict(name="mass", quantity=q, unit="kg"),
                dict(name="fraction", quantity=factor, unit="1"),
            ],
        ),
    )
    assert not response.is_error
    assert isinstance(response.content[0], TextContent)
    return json.loads(response.content[0].text)


def convert(row, result):
    row["adoption"].update(basis="converted", basis_reason="converted to solids")
    row["conversion"] = {
        k: result[k] for k in ("quantity", "unit", "formula", "calculation_id")
    }
    row["conversion"]["ref"] = "file#paragraph 2"


def test_schema_and_duplicate_provider_for_independent_records(sample):
    control, doc, row, _ = sample
    assert fits({"ok": True, "schema": SCHEMA})
    another = deepcopy(row)
    another["id"] = "other"
    doc["data"]["items"].append(another)
    assert control.validate(doc)[0]["code"] == "duplicate"
    another["trace"][0]["ref"] = "file#paragraph 5"
    result = {}
    assert not control.validate(doc, {}, result)
    assert len(result["accounting"]) == 2
    assert list(result["provider_receipts"]) == [RID]
    assert (
        control.call("read", provider_receipt_id=RID)["provider"]["process_id"]
        == "plant"
    )
    assert not control.call("read", provider_receipt_id="../secret")["ok"]


@pytest.mark.parametrize(
    "field,new",
    [
        ("quantity", 17),
        ("formula", "mass+fraction"),
        ("calculation_id", "calc_" + "b" * 24),
    ],
)
def test_receipt_requires_actual_result_even_for_same_unit(sample, field, new):
    control, doc, row, _ = sample
    receipt = calc()
    convert(row, receipt)
    records, export = {}, {}
    assert not control.validate(doc, records, export)
    assert list(records.values()) == [receipt]
    assert export["accounting"][0]["quantity"] == 10
    assert row["quantity"] == 40
    row["conversion"][field] = new
    assert control.validate(doc)[0]["code"] == "calculation"


def test_receipt_must_include_current_source_quantity(sample):
    control, doc, row, _ = sample
    convert(row, calc(42))
    assert control.validate(doc)[0]["code"] == "calculation"
    del row["conversion"]
    assert control.validate(doc)[0]["code"] == "calculation"


def test_derived_value_is_checked_against_primary_field(sample):
    control, doc, row, _ = sample
    result = calc()
    row["trace"][0]["fields"] = ["observed"]
    row["trace"].append(
        dict(
            origin="derived",
            actor="editor",
            ref="file#paragraph 2",
            formula=result["formula"],
            calculation_id=result["calculation_id"],
            fields=["quantity"],
        )
    )
    assert control.validate(doc)[0]["code"] == "calculation"
    row["quantity"] = 10
    assert not control.validate(doc)
    del row["trace"][-1]["calculation_id"]
    assert control.validate(doc)[0]["code"] == "calculation"


@pytest.mark.parametrize(
    "field,new",
    [
        ("flow_id", "other-flow"),
        ("process_id", "other-plant"),
        ("unit", "m3"),
        ("provider_receipt_id", "other"),
        ("ok", False),
        ("flow_description", "unrelated"),
    ],
)
def test_provider_pair_and_definition_bound_to_real_response(sample, field, new):
    control, doc, row, path = sample
    record = json.loads(path.read_bytes())
    record[field] = new
    atomic_json(path, record)
    assert control.validate(doc)[0]["code"] == "provider"


def test_current_run_only_and_no_manual_tool_reference(sample):
    control, doc, row, _ = sample
    assert not control.validate(doc)
    for wrong in ("provider was checked", "lookup: " + RID, "provider_" + "b" * 24):
        row["trace"][1]["ref"] = wrong
        assert control.validate(doc)[0]["code"] == "reference"
    row["trace"][1]["ref"] = RID
    control.spec["run_id"] = "other"
    assert control.validate(doc)[0]["code"] == "provider"


@pytest.mark.parametrize(
    "patch",
    [
        {"basis": "unknown"},
        {"boundary": "overlap"},
        {"boundary": "unknown"},
        {"transport_review": "unresolved"},
    ],
)
def test_unresolved_rows_can_be_kept_but_never_counted(sample, patch):
    control, doc, row, _ = sample
    row["adoption"].update(patch)
    assert control.validate(doc)[0]["code"] == "hold"
    row["adoption"]["status"] = "held"
    assert control.validate(doc)[0]["code"] == "coverage"
    doc.update(coverage="partial", gaps=["Needs review"])
    exported = {}
    assert not control.validate(doc, {}, exported)
    assert not exported["accounting"] and RID in exported["provider_receipts"]


def test_boundary_conflict_blocks_related_rows_not_unrelated_rows(sample):
    control, doc, row, path = sample
    other = deepcopy(row)
    other.update(id="single", flow="service")
    other["trace"][0]["ref"] = "file#other"
    doc["data"]["items"].append(other)
    doc.update(coverage="partial", gaps=["scope"])
    row["adoption"].update(status="held", boundary="overlap", related_ids=["single"])
    assert control.validate(doc)[0]["code"] == "hold"
    row["adoption"]["related_ids"] = []
    exported = {}
    assert not control.validate(doc, {}, exported)
    assert [r["id"] for r in exported["accounting"]] == ["single"]
    record = json.loads(path.read_bytes())
    record["transport_inputs"] = {"status": "detected", "count": 2}
    atomic_json(path, record)
    assert control.validate(doc)[0]["code"] == "hold"
    other["adoption"]["transport_review"] = "unrelated"
    assert not control.validate(doc)
    other["adoption"]["related_ids"] = ["ink"]
    assert control.validate(doc)[0]["code"] == "hold"
    other["adoption"]["transport_review"] = "distinct"
    assert not control.validate(doc)


def test_old_mapping_remains_readable_but_has_no_accounting(sample):
    _, doc, row, _ = sample
    old = load_schema(
        Path(__file__).resolve().parents[2] / "harness/schemas/legacy/mapping-v2.json"
    )
    doc["type"] = "mapping@2"
    del row["adoption"]
    assert not validate(doc, old)
    assert validate(doc, SCHEMA)


def test_oversized_provider_evidence_can_be_read_without_paths(sample):
    control, _, _, path = sample
    record = json.loads(path.read_bytes())
    record["flow_description"] = "長" * 4000
    record["process_description"] = "技" * 1800
    atomic_json(path, record)
    result = control.call("read", provider_receipt_id=RID)
    assert result["has_more"] and fits(result)
    second = control.call("read", provider_receipt_id=RID, offset=result["next_offset"])
    assert json.loads(result["text"] + second["text"]) == record
    assert not control.call("read", provider_receipt_id=RID, source="file")["ok"]


def test_reuse_of_receipt_from_another_inventory_value_fails(sample):
    control, doc, row, _ = sample
    row["inventory_id"] = "primary"
    control.spec["metadata"]["mapping_ids"] = ["primary"]
    control.spec["inputs"]["inventory"] = {
        "data": {
            "items": [
                dict(id="primary", quantity=40, unit="kg", state="known"),
                dict(
                    id="ratio", role="parameter", quantity=0.8, unit="1", state="known"
                ),
            ]
        }
    }
    result = call(
        "evaluate",
        {
            "expression": "a*b",
            "unit": "kg",
            "inputs": [
                dict(name="a", quantity=40, unit="kg", item_id="primary"),
                dict(name="b", quantity=0.5, unit="1", item_id="ratio"),
            ],
        },
    )
    assert isinstance(result.content[0], TextContent)
    convert(row, json.loads(result.content[0].text))
    assert control.validate(doc)[0]["code"] == "calculation"


def test_partial_keeps_only_independent_ready_rows_and_checks_held_receipts(sample):
    control, data, first, _ = sample
    data.update(coverage="partial", gaps=["Only detail is charged"])
    second = deepcopy(first)
    second["id"] = "another"
    second["trace"][0]["ref"] = "file#paragraph 8"
    aggregate = deepcopy(first)
    aggregate.update(id="batch", flow="Total", role="total", quantity=80)
    aggregate["trace"][0].update(ref="file#paragraph 9", raw=dict(value=80, unit="kg"))
    aggregate["adoption"]["status"] = "held"
    data["data"]["items"].extend([second, aggregate])
    for row in (first, second):
        row["parent_id"] = "batch"
    result = {}
    assert not control.validate(data, {}, result)
    assert [(r["id"], r["quantity"]) for r in result["accounting"]] == [
        ("ink", 40),
        ("another", 40),
    ]
    aggregate["adoption"]["status"] = "ready"
    assert control.validate(data)[0]["code"] == "duplicate"
    for row in (first, second):
        row["adoption"]["status"] = "held"
    result = {}
    assert not control.validate(data, {}, result)
    assert [r["id"] for r in result["accounting"]] == ["batch"]
    first["trace"][0]["raw"]["value"] = "unrelated text"
    assert control.validate(data)[0]["code"] == "adoption"
    first["trace"][0]["raw"]["value"] = 40
    first["adoption"]["provider_receipt_id"] = first["trace"][1]["ref"] = (
        "provider_" + "b" * 24
    )
    assert control.validate(data)[0]["code"] == "provider"


def test_partial_conversion_needs_valid_result_in_both_ready_and_held(sample):
    c, data, row, _ = sample
    data.update(coverage="partial", gaps=["Missing material specification"])
    convert(row, calc())
    for state in ("ready", "held"):
        row["adoption"]["status"] = state
        assert not c.validate(data)
        row["conversion"]["quantity"] = 11
        assert c.validate(data)[0]["code"] == "calculation"
        row["conversion"]["quantity"] = 10
