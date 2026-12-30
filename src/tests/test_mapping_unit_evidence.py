"""Independent literal measurements, calculation reuse and unsupported unit assumptions."""

import hashlib

import pytest

from backend.lca import cell_evidence
from tests.test_mapping_actions import choose, compute, ok
from tests.test_text_evidence import stage

pytest_plugins = ["tests.test_mapping_actions"]


def observation(value, unit):
    raw = {"value": value, "unit": unit}
    trace = [{"origin": "source", "ref": "s-actual#L1", "raw": raw}]
    return {"type": "mapping@4", "data": {"items": [{"trace": trace}]}}


@pytest.mark.parametrize(
    "printed, accepted, rejected",
    [
        ("tons", "tons", "t"),
        ("TON", "ton", "short ton"),
        ("long tons", "long ton", "tonne"),
        ("metric tons", "t", "kg"),
        ("tonnes", "公吨", "long ton"),
        ("gallons", "gal", "US gallon"),
        ("US gallons", "US gallon", "imperial gallon"),
        ("千瓦时", "kWh", "MWh"),
        ("kg", "公斤", "t"),
        ("m³", "m3", "L"),
    ],
)
def test_unit_attached_to_the_literal_applies_to_trace_basis_and_operands(
    tmp_path, printed, accepted, rejected
):
    project, meta, _ = stage(tmp_path, f"batch count 8,123 {printed}\n".encode())
    assert not cell_evidence.check_cells(project, observation(8123, accepted), meta)
    bad = observation(8123, rejected)
    bad["reference_flow"] = dict(ref="s-actual#L1", quantity=8123, unit=rejected)
    errors = cell_evidence.check_cells(project, bad, meta)
    assert {e["path"] for e in errors} == {
        "/data/items/0/trace/0/ref",
        "/reference_flow/ref",
    }
    bad["type"] = "mapping@3"
    assert not cell_evidence.check_cells(project, bad, meta)
    rec = dict(inputs=[dict(ref="s-actual#L1", quantity=8123, unit=rejected)])
    errors = cell_evidence.check_calculation_inputs(project, meta, {"step": rec})
    assert errors[0]["path"] == "/calculations/step/inputs/0/ref"


@pytest.mark.parametrize(
    "text,unit",
    [
        ("收料 18 kg，另有 18 t", "t"),
        ("表计读数 18\nkg", "t"),
        ("18 kg/L", "g"),
        ("18 t·km", "kg"),
        ("18 tonnes/year", "kg"),
        ("18 gallons (US)", "US gallons"),
        ("18 kWh", "kWh per lot"),
        ("18 pcs", "bundle"),
    ],
)
def test_no_guess_from_unrelated_or_compound_units(tmp_path, text, unit):
    project, meta, _ = stage(tmp_path, text.encode())
    assert not cell_evidence.check_cells(project, observation(18, unit), meta)


def test_ambiguous_receipt_in_an_auxiliary_comparison_still_checked(editor):
    path = editor.project._file("sources/src/raw")
    path.write_text("materials\npack 13 kg\nshipment 95 tons\nscenario 1000 kg/ton")
    editor.spec["metadata"]["sources"][0]["sha256"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    ok(editor, "read")
    ok(
        editor,
        "map_item",
        **choose(
            flow="packaging",
            observations=[dict(source="src", line=2, value=13, unit="kg")],
        ),
    )
    given = dict(name="mass", quantity=95, unit="tons", ref="src#L3")
    calc = compute(expression="mass*1000", inputs=[given], unit="kg")
    before = ok(editor, "read")
    bad = editor.call(
        "map_summary", database_status="available", gaps=["comparison " + calc]
    )
    assert not bad["ok"] and "制式" in bad["error"]
    assert ok(editor, "read") == before
    explicit = compute(
        expression="mass*factor",
        inputs=[
            given,
            dict(name="factor", quantity=1000, unit="kg/ton", ref="src#L4"),
        ],
        unit="kg",
    )
    ok(
        editor,
        "map_summary",
        database_status="available",
        gaps=["scenario " + explicit],
    )
    receipt = ok(editor, "deliver")["receipt"]
    assert [r["quantity"] for r in receipt["accounting"]] == [13]
    assert list(receipt["calculations"]) == [explicit]


def net(**params):
    return compute(
        expression="received - returned",
        inputs=[
            dict(name="received", quantity=13, unit="kg", ref="src#L2"),
            dict(name="returned", quantity=3, unit="kg", ref="src#L3"),
        ],
        unit="kg",
        **params,
    )


def recorded(calc, final):
    return choose(
        flow="treated fiber",
        observations=[
            dict(source="src", line=2, value=13, unit="kg"),
            dict(source="src", line=3, value=3, unit="kg"),
        ],
        calculation_id=calc,
        conversion_id=final,
    )


def scaled(calc):
    return compute(
        expression="net*0.62", inputs=[dict(name="net", calculation_id=calc)], unit="kg"
    )


def test_linked_primary_receipt_works_without_retyping_derived_quantity(editor):
    ok(editor, "read")
    qty = net()
    other = net()
    result = editor.call("map_item", **recorded(qty, scaled(other)))
    assert not result["ok"] and "具名输入" in result["error"]
    final = scaled(qty)
    ok(editor, "map_item", **recorded(qty, final))
    ok(editor, "map_summary", database_status="available")
    receipt = ok(editor, "deliver")["receipt"]
    assert set(receipt["calculations"]) == {qty, final}
    assert [x["quantity"] for x in receipt["accounting"]] == [6.2]


@pytest.mark.parametrize("legacy", [False, True])
def test_link_does_not_silently_replace_rounded_adopted_quantity(editor, legacy):
    import json

    from backend.lca import calculations

    ok(editor, "read")
    qty = compute(
        expression="received/3",
        inputs=[dict(name="received", quantity=13, unit="kg", ref="src#L2")],
        unit="kg",
        places=1,
    )
    folder = calculations.directory(editor.project, editor.spec["run_id"])
    path = folder / (qty + ".json")
    value = json.loads(path.read_bytes())
    assert value["quantity"] == 13 / 3 and value["rounded_quantity"] == 4.3
    if legacy:
        value["quantity"] = value.pop("rounded_quantity")
        path.write_text(json.dumps(value))
    result = editor.call("map_item", **recorded(qty, scaled(qty)))
    if legacy:
        assert not result["ok"] and "未舍入" in result["error"]
    else:
        assert result["ok"]


def test_shared_direct_cell_is_a_warning_not_a_denial_of_independent_uses(editor):
    ok(editor, "read")
    for idx, address in enumerate(["Utility!C4", "'utility'!$C$4"]):
        ok(
            editor,
            "map_item",
            **choose(
                id=f"line-{idx}",
                flow=f"per-machine supply {idx}",
                observations=[dict(source="sheet", cell=address, unit="kg")],
            ),
        )
    ok(editor, "map_summary", database_status="available")
    preflight = ok(editor, "validate")
    assert preflight["valid"]
    warning = preflight["mapping_warnings"]
    assert len(warning) == 1 and warning[0]["code"] == "shared_amount"
    assert warning[0]["path"] == "/data/items/1"
    receipt = ok(editor, "deliver")["receipt"]
    assert receipt["mapping_warnings"] == warning
    assert [r["quantity"] for r in receipt["accounting"]] == [36, 36]


@pytest.mark.parametrize("same_source", [False, True])
def test_review_component_from_adopted_charge_without_blocking_it(editor, same_source):
    ok(editor, "read")
    ok(
        editor,
        "map_item",
        **choose(
            flow="purchased assembly",
            observations=[dict(source="src", line=2, value=13, unit="kg")],
        ),
    )
    line, value = (2, 13) if same_source else (5, 8)
    portion = compute(
        expression="gross/2",
        inputs=[dict(name="gross", quantity=value, unit="kg", ref=f"src#L{line}")],
        unit="kg",
    )
    component = scaled(portion)
    ok(
        editor,
        "map_item",
        **choose(
            id="cover",
            flow="covering",
            observations=[dict(source="src", line=line, value=value, unit="kg")],
            calculation_id=component,
        ),
    )
    ok(editor, "map_summary", database_status="available")
    receipt = ok(editor, "deliver")["receipt"]
    assert len(receipt["accounting"]) == 2
    assert bool(receipt.get("mapping_warnings")) is same_source
