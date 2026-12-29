"""Output basis checks with staged originals and receipts issued by the offline tool."""

from copy import deepcopy

import pytest

from backend.lca import calculations
from backend.lca.definitions import load_schema, validate
from tests.test_mapping_actions import PRIMARY, SCHEMAS, compute, make, ok

pytest_plugins = ["tests.test_mapping_actions"]


@pytest.fixture
def prepared(editor, tmp_path):
    editor.spec["agents"]["editor"]["mapping_tools"] = "compact"
    editor = make(editor.project, editor.spec, tmp_path, "editor")
    ok(editor, "read")
    ok(
        editor,
        "map_record",
        id="supply",
        flow="packed input",
        reason="record delivery",
        observations=[dict(source="src", line=2, value=13, unit="kg")],
    )
    ok(
        editor,
        "map_select",
        id="supply",
        receipt=PRIMARY,
        state="matched",
        basis_quote="net output",
        reason="same reference unit at supplier gate",
        boundary="clear",
        fulfillment="not_required",
    )
    ok(editor, "map_summary", database_status="available")
    return editor


def output_calc(**changes):
    return compute(
        expression="received - returned",
        unit="kg",
        inputs=[
            {**dict(name="received", quantity=13, unit="kg", ref="src#L2"), **changes},
            dict(name="returned", quantity=3, unit="kg", ref="src#L3"),
        ],
    )


def basis(control, ref, quantity=10, unit="kg"):
    data = ok(control, "read")["data"]
    data["reference_flow"] = dict(name="output", quantity=quantity, unit=unit, ref=ref)
    return data


def test_derived_basis_does_not_rescale_or_duplicate_independent_quantity(prepared):
    first = output_calc()
    final = compute(
        expression="net + other",
        unit="kg",
        inputs=[
            dict(name="net", calculation_id=first),
            dict(name="other", quantity=8, unit="kg", ref="src#L5"),
        ],
    )
    ok(prepared, "map_summary", reference_flow={"name": "lot", "calculation_id": final})
    doc = ok(prepared, "read")["data"]
    assert doc["reference_flow"] == dict(name="lot", ref=final, quantity=18, unit="kg")
    records = {}
    assert not prepared.validate(doc, records)
    assert set(records) == {first, final}
    saved = ok(prepared, "deliver")["receipt"]
    assert saved["calculations"] == records
    assert [a["quantity"] for a in saved["accounting"]] == [13]


def test_ambiguous_or_unsubstantiated_basis_leaves_prior_basis_unchanged(prepared):
    observation = dict(source="src", line=4, unit="pcs", value=6)
    ok(
        prepared,
        "map_summary",
        reference_flow={"name": "output", "observation": observation},
    )
    initial = ok(prepared, "read")
    for change in (
        {},
        dict(observation=observation, calculation_id=output_calc()),
        dict(calculation_id=output_calc(ref="src#L4")),
        dict(calculation_id=compute(expression="x*2", values={"x": 5}, unit="kg")),
    ):
        assert not prepared.call(
            "map_summary", reference_flow={"name": "output", **change}
        )["ok"]
        assert ok(prepared, "read") == initial


@pytest.mark.parametrize(
    "change",
    [
        {"quantity": 13},
        {"unit": "t"},
        {"ref": "calc_" + "9" * 24},
    ],
)
def test_receipt_requires_exact_basis_and_active_run(prepared, change):
    data = basis(prepared, output_calc())
    data["reference_flow"].update(change)
    assert prepared.validate(data)[0]["path"] == "/reference_flow/" + next(iter(change))


@pytest.mark.parametrize(
    "location, code",
    [
        ("missing#L2", "reference"),
        ("src#", "reference"),
        ("src#L1", "text_evidence"),
        ("sheet#Utility!C4", "cell_evidence"),
    ],
)
def test_calculated_basis_checks_originals_through_upstream_chain(
    prepared, location, code
):
    calc = output_calc(ref=location)
    scaled = compute(
        expression="net * 1000",
        unit="g",
        inputs=[dict(name="net", calculation_id=calc)],
    )
    errors = prepared.validate(basis(prepared, scaled, 10000, "g"))
    assert errors[0]["code"] == code
    assert errors[0]["path"] == f"/calculations/{calc}/inputs/0/ref"


def test_missing_upstream_and_unnamed_calculations(prepared):
    calc = output_calc()
    scaled = compute(
        expression="net * 1000",
        unit="g",
        inputs=[dict(name="net", calculation_id=calc)],
    )
    folder = calculations.directory(prepared.project, prepared.spec["run_id"])
    (folder / (calc + ".json")).unlink()
    for key in (scaled, compute(expression="10000", unit="g")):
        assert (
            prepared.validate(basis(prepared, key, 10000, "g"))[0]["code"]
            == "calculation"
        )


def test_literal_basis_and_binding_to_immutable_inventory(prepared):
    data = basis(prepared, "sheet#Utility!C4", 36, "MJ")
    assert not prepared.validate(data)
    data["reference_flow"]["quantity"] = 1
    assert prepared.validate(data)[0]["code"] == "cell_evidence"
    meta = deepcopy(prepared.spec["metadata"])
    meta["inventory_basis"] = dict(name="output", quantity=10, unit="kg")
    doc = basis(prepared, "inventory#/reference_flow")
    assert not validate(doc, prepared.spec["schema"], meta)
    doc["reference_flow"]["ref"] = output_calc()
    assert validate(doc, prepared.spec["schema"], meta)[0]["path"] == "/reference_flow"


def test_calculated_basis_not_enabled_for_archived_v3(prepared):
    old = basis(prepared, output_calc())
    old["type"] = "mapping@3"
    del old["data"]["items"][0]["adoption"]["fulfillment"]
    errors = validate(
        old, load_schema(SCHEMAS / "legacy/mapping-v3.json"), prepared.spec["metadata"]
    )
    assert errors[0]["path"] == "/reference_flow/ref"
