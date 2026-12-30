"""Receipt adoption through the normal foreground and mapping controls."""

from copy import deepcopy

import pytest

from backend.lca import calculations
from backend.lca.storage import atomic_json, load_json
from tests.test_mapping_actions import ALT, compute, make, ok
from tests.test_mapping_shortcuts import choose
from tests.test_upstream_partial import foreground

pytest_plugins = ["tests.test_mapping_actions"]


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    initial, doc, source = foreground(tmp_path, b"sludge 20 kg\n")
    initial.spec["agents"]["editor"]["controls"].append("read_receipt")
    author = make(initial.project, initial.spec, tmp_path, "editor")
    source["trace"][0]["ref"] = "s-actual#L1"
    ok(author, "read")
    ok(author, "edit", changes=[dict(op="replace", path="", value=doc)])
    folder = calculations.directory(author.project, "trial")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    rid = compute(
        expression="gross/3",
        inputs=[dict(name="gross", quantity=20, unit="kg", item_id=source["id"])],
        unit="kg",
        places=1,
    )
    trace = dict(
        fields=["quantity"],
        origin="derived",
        ref="s-actual#L1",
        actor="editor",
        calculation_id=rid,
    )
    row = dict(source, id="fraction", flow="fraction", trace=[trace])
    del row["quantity"], row["unit"]
    return author, row, rid


@pytest.mark.parametrize(
    "path", ["fields", "/data/items/-", "/data/items/1", "/data/items", "/data", ""]
)
def test_complete_row_adoption_uses_receipt_and_preserves_partial_status(
    inventory, path
):
    author, row, rid = inventory
    original = deepcopy(row)
    rec = ok(author, "read", calculation_id=rid)["calculation"]
    if path == "fields":
        ok(author, "edit", path="data.items[]", fields=row)
    else:
        doc = ok(author, "read")["data"]
        items = doc["data"]["items"]
        items.append(row)
        if path == "/data/items/1":
            ok(author, "edit", changes=[dict(op="add", path="/data/items/-", value={})])
        values = {"": doc, "/data": doc["data"], "/data/items": items}
        operation = "add" if path.endswith("/-") else "replace"
        ok(
            author,
            "edit",
            changes=[dict(op=operation, path=path, value=values.get(path, row))],
        )
    assert row == original
    data = ok(author, "read")["data"]
    assert data["coverage"] == "partial" and data["gaps"]
    saved = data["data"]["items"][1]
    assert saved["quantity"] == rec["quantity"] == 20 / 3
    assert saved["unit"] == "kg" and rec["rounded_quantity"] == 6.7
    assert saved["trace"] == [
        dict(row["trace"][0], formula="gross/3", inputs=rec["inputs"])
    ]
    assert ok(author, "validate")["valid"]
    assert ok(author, "deliver")["receipt"]["calculations"][rid] == rec


@pytest.mark.parametrize(
    "field,value",
    [
        ("quantity", 6.7),
        ("unit", "g"),
        ("formula", "gross/2"),
        ("inputs", []),
        ("calculation_id", "calc_" + "0" * 24),
        ("calculation_id", "../wrong"),
    ],
)
def test_explicit_shortcut_conflicts_reject_whole_edit(inventory, field, value):
    author, row, _ = inventory
    target = row if field in ("quantity", "unit") else row["trace"][0]
    target[field] = value
    before = ok(author, "read")
    rejected = author.call(
        "edit",
        changes=[
            dict(op="replace", path="/coverage", value="complete"),
            dict(op="add", path="/data/items/-", value=row),
        ],
    )
    assert not rejected["ok"] and field in rejected["error"]
    assert ok(author, "read") == before


def test_missing_receipt_permission_cannot_expand(inventory, tmp_path):
    author, row, rid = inventory
    spec = deepcopy(author.spec)
    spec["agents"]["editor"]["controls"].remove("read_receipt")
    denied = make(author.project, spec, tmp_path, "editor")
    ok(denied, "read")
    assert not denied.call("read", calculation_id=rid)["ok"]
    ok(denied, "edit", path="data.items[]", fields=row)
    assert ok(denied, "read", item_ids=[row["id"]])["items"] == [row]
    assert not ok(denied, "validate")["valid"]


def test_receipt_precision_and_upstream_evidence_are_both_checked(inventory):
    author, row, rid = inventory
    path = calculations.directory(author.project, "trial") / (rid + ".json")
    original = load_json(path)
    atomic_json(path, dict(original, quantity=6.7))
    assert not author.call("edit", path="data.items[]", fields=row)["ok"]
    atomic_json(path, original)
    ok(author, "edit", path="data.items[]", fields=row)
    ok(author, "edit", path="data.items[0]", fields={"id": "other"})
    assert not ok(author, "validate")["valid"]
    assert not author.call("deliver")["accepted"]


def test_nested_foreground_step_rechecks_its_operands(inventory):
    author, row, rid = inventory
    middle = compute(
        expression="x*2", inputs=[dict(name="x", calculation_id=rid)], unit="kg"
    )
    row["trace"][0]["calculation_id"] = compute(
        expression="x/2", inputs=[dict(name="x", calculation_id=middle)], unit="kg"
    )
    ok(author, "edit", path="data.items[]", fields=row)
    assert ok(author, "validate")["valid"]
    path = calculations.directory(author.project, "trial") / (middle + ".json")
    rec = load_json(path)
    rec["inputs"][0]["quantity"] = 6.7
    atomic_json(path, rec)
    assert "未舍入" in ok(author, "validate")["errors"][0]["message"]


def test_mapping_rechecks_linked_basis_operands(editor, tmp_path):
    editor.spec["agents"]["editor"].update(mapping_tools="compact")
    author = make(editor.project, editor.spec, tmp_path, "editor")
    ok(author, "read")
    ok(
        author,
        "map_record",
        id="r",
        flow="mass",
        observations=[dict(source="S1", line=2, value=13, unit="kg")],
        reason="weighed",
    )
    rid = compute(
        expression="x/3",
        inputs=[dict(name="x", quantity=13, unit="kg", ref="src#L2")],
        unit="kg",
        places=1,
    )
    basis = compute(
        expression="x*3", inputs=[dict(name="x", calculation_id=rid)], unit="kg"
    )
    ok(author, "map_summary", reference_flow=dict(name="lot", calculation_id=basis))
    assert ok(author, "validate")["valid"]
    path = calculations.directory(author.project, "trial") / (basis + ".json")
    rec = load_json(path)
    rec["inputs"][0]["unit"] = "g"
    atomic_json(path, rec)
    assert "未舍入" in ok(author, "validate")["errors"][0]["message"]


def test_derived_mapping_auto_converts_using_the_exact_receipt(editor, tmp_path):
    editor.spec["agents"]["editor"].update(
        mapping_tools="compact", tools=["calculation.convert"]
    )
    author = make(editor.project, editor.spec, tmp_path, "editor")
    ok(author, "read")
    rid = compute(
        expression="gross/7",
        inputs=[dict(name="gross", quantity=36, unit="MJ", ref="sheet#Utility!C4")],
        unit="MJ",
        places=1,
    )
    ok(
        author,
        "map_record",
        id="filled",
        flow="power",
        observations=[dict(source="S2", cell="Utility!C4", unit="MJ")],
        calculation_id=rid,
        reason="metered over seven batches",
    )
    selected = ok(author, "map_select", **choose(receipt=ALT, basis_quote="@flow_name"))
    ok(author, "map_summary", database_status="available")
    receipt = ok(author, "deliver")["receipt"]
    conversion = receipt["calculations"][selected["auto_conversion"]]
    assert conversion["inputs"][0]["calculation_id"] == rid
    assert conversion["inputs"][0]["quantity"] == 36 / 7
    assert conversion["exact"] == "10/7"
    assert receipt["accounting"][0]["quantity"] == 10 / 7
