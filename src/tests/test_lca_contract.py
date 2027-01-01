"""Synthetic data only. A valid document can still need scientific review."""

import json
import shutil
from pathlib import Path

import pytest

from backend.lca.definitions import Catalog, mapping_eligible, validate
from backend.lca.planning import Plan, resolve
from backend.lca.storage import Project, load_json

HARNESS = Path(__file__).resolve().parents[2] / "harness"
SCHEMA = load_json(HARNESS / "schemas/foreground.json")


@pytest.fixture
def inventory():
    return {
        "id": "inventory",
        "type": "foreground@5",
        "context": {"product": "试验件"},
        "coverage": "complete",
        "gaps": [],
        "reference_flow": {"name": "成品", "quantity": 3, "unit": "件"},
        "data": {
            "items": [
                {
                    "id": "I1",
                    "role": "flow",
                    "flow": "水",
                    "process": "冲洗",
                    "scenario": "试产",
                    "direction": "input",
                    "exchange": "external",
                    "kind": "清洗水",
                    "quantity": 12,
                    "unit": "kg",
                    "basis": "每次交付 3 件",
                    "state": "known",
                    "trace": [
                        {
                            "fields": ["quantity"],
                            "origin": "derived",
                            "actor": "writer",
                            "ref": "source#p1",
                            "inputs": [
                                {"name": "日用水", "quantity": 24, "unit": "kg/d"},
                                {"name": "日产量", "quantity": 6, "unit": "件/d"},
                            ],
                            "formula": "24 × 3 / 6",
                        }
                    ],
                }
            ]
        },
    }


def test_amounts_and_numeric_evidence(inventory):
    row = inventory["data"]["items"][0]
    trace = row["trace"][0]
    assert not validate(inventory, SCHEMA)
    for unit in ("m³·d⁻¹", "kg/day", "kWh d^-1", "kmol/h", "kg/日"):
        row["unit"] = unit
        assert validate(inventory, SCHEMA)[0]["path"] == "/data/items/0/unit"
    row["unit"] = "kg"
    row["quantity"] = 9  # Contradicts formula. No scientific judgment by the host.
    assert not validate(inventory, SCHEMA)
    trace["inputs"][0]["quantity"] = float("inf")
    assert validate(inventory, SCHEMA)[0]["code"] == "finite"
    del trace["inputs"]
    assert "inputs" in validate(inventory, SCHEMA)[0]["message"]
    # A second, justified assumption must not waive missing numeric inputs.
    row["trace"].append(dict(trace, origin="assumption", reason="试产"))
    assert validate(inventory, SCHEMA)
    row["trace"].pop()
    trace.update(origin="assumption", reason="按试产假设")
    assert not validate(inventory, SCHEMA)
    trace.update(origin="unsupported")
    assert validate(inventory, SCHEMA)


def test_basis_boundary_and_no_self_signoff(inventory):
    row = inventory["data"]["items"][0]
    for category in ("internal", "waste", "emission", "external", "unknown"):
        row["exchange"] = category
        assert not validate(inventory, SCHEMA)
    del row["exchange"]
    assert validate(inventory, SCHEMA)
    row["exchange"] = "external"
    row["trace"][0]["review"] = "verified"
    assert validate(inventory, SCHEMA)
    del row["trace"][0]["review"]
    for number in (None, 0, "3", float("nan")):
        inventory["reference_flow"]["quantity"] = number
        assert validate(inventory, SCHEMA)
    del inventory["reference_flow"]
    assert validate(inventory, SCHEMA)
    inventory.update(
        data={"items": []},
        coverage="no_data",
        gaps=["缺基准"],
        evidence=["台账未报告产量"],
    )
    assert not validate(inventory, SCHEMA)
    assert validate(inventory, SCHEMA, {"conversion": True})


def test_legacy_history_stays_immutable_on_mapping_and_revision(tmp_path, inventory):
    shutil.copytree(
        HARNESS, tmp_path / "harness", ignore=shutil.ignore_patterns("__pycache__")
    )
    p = Project(tmp_path, "test")
    inventory["type"] = "foreground@1"
    del inventory["reference_flow"]
    row = inventory["data"]["items"][0]
    del row["role"]
    del row["exchange"]
    row["unit"] = "kg/d"
    row["trace"][0]["review"] = "verified"
    del row["trace"][0]["inputs"]
    previous = load_json(HARNESS / "schemas/legacy/foreground.json")
    assert not validate(inventory, previous)
    p.start("foreground", "old", inventory)
    p.deliver(
        "foreground",
        "old",
        p.read("foreground")["revision"],
        lambda v: validate(v, previous),
    )
    with pytest.raises(ValueError, match="绑定"):
        Plan(workflow="mapping", input_kind="standard", inventory="v1")
    with pytest.raises(ValueError, match="父版结构"):
        resolve(
            tmp_path,
            p,
            Plan(
                workflow="foreground",
                mode="revise",
                base="v1",
                notes="改一项",
                fields={"product": "试验件", "basis": "批次"},
            ),
        )
    task = resolve(
        tmp_path,
        p,
        Plan(workflow="mapping", notes="研究说明", fields={"database": "trial"}),
    )
    assert {"inventory", "baseline", "inherited"}.isdisjoint(task)
    assert "旧版 foreground@1" not in task["nodes"][0]["agents"]["editor"]["prompt"]
    assert validate(dict(inventory, type="foreground@5"), SCHEMA)
    assert (
        p.version("foreground", "v1")["data"]["items"][0]["trace"][0]["review"]
        == "verified"
    )
    assert p.version("foreground", "v1") == inventory
    assert "legacy" not in Catalog(tmp_path).schemas


def test_foreground_schema_fits_one_mcp_response():
    assert (
        len(json.dumps({"ok": True, "schema": SCHEMA}, ensure_ascii=False).encode())
        < 16 * 1024
    )


def test_v3_is_frozen_and_has_no_group_selection(inventory):
    inventory["type"] = "foreground@3"
    del inventory["data"]["items"][0]["role"]
    previous = load_json(HARNESS / "schemas/legacy/foreground-v3.json")
    assert not validate(inventory, previous)
    assert mapping_eligible(inventory) == ["I1"]
    assert validate(inventory, SCHEMA)


def test_roles_and_exclusive_mapping_scope(inventory):
    rows = inventory["data"]["items"]
    row = rows[0]
    for role in (None, "other", "component", "total"):
        row["role"] = role
        assert validate(inventory, SCHEMA)
    row["role"] = "flow"
    for field in ("parent_id", "map_as"):
        row[field] = "total"
        assert validate(inventory, SCHEMA)
        del row[field]
    total = dict(row, id="T", role="total", map_as="components")
    rows.append(total)
    assert validate(inventory, SCHEMA)[0]["path"].endswith("/map_as")
    part = dict(row, id="P", role="component")
    rows.append(part)
    for parent in ("missing", "I1", "P"):
        part["parent_id"] = parent
        assert validate(inventory, SCHEMA)
    part["parent_id"] = "T"
    assert not validate(inventory, SCHEMA)
    assert mapping_eligible(inventory) == ["I1", "P"]
    total["map_as"] = "total"
    assert not validate(inventory, SCHEMA)
    assert mapping_eligible(inventory) == ["I1", "T"]


def test_legacy_mapping_only_matches_eligible_ids():
    schema = load_json(HARNESS / "schemas/legacy/mapping-v1.json")
    row = dict(
        id="M",
        inventory_id="T",
        state="matched",
        reason="匹配",
        candidates=[dict(id="X", name="候选")],
        selected="X",
        trace=[dict(fields=["selected"], origin="tool", actor="reader", ref="db")],
    )
    data = dict(
        type="mapping@1",
        id="map",
        context={},
        coverage="complete",
        gaps=[],
        data=dict(items=[row]),
    )
    meta = {"inventory_ids": ["T", "P"], "mapping_ids": ["P"]}
    for state in ("matched", "proxy"):
        row.update(state=state, inventory_id="T")
        assert validate(data, schema, meta)[0]["code"] == "mapping"
        row["inventory_id"] = "P"
        assert not validate(data, schema, meta)
    del row["selected"]
    for state in ("excluded", "pending", "unmatched"):
        row.update(state=state, inventory_id="T")
        assert not validate(data, schema, meta)
    row["inventory_id"] = "missing"
    assert validate(data, schema, meta)[0]["code"] == "reference"


def _reading(field="quantity"):
    return {
        "fields": [field],
        "origin": "source",
        "actor": "reader",
        "ref": "source#p.2@0.5,0,1,0.5",
        "raw": {"value": 12, "unit": "kg"},
    }


def test_parameter_input_is_not_an_exchange_or_standalone_handoff(inventory):
    rows = inventory["data"]["items"]
    row = rows.pop()
    reading = dict(_reading(), raw={"value": 24, "unit": "kg/d"})
    param = dict(
        row,
        id="rate",
        role="parameter",
        flow="日用水",
        quantity=24,
        unit="kg/d",
        trace=[reading],
    )
    rows.append(param)
    for field in ("direction", "exchange"):
        assert validate(inventory, SCHEMA)
        del param[field]
    assert not validate(inventory, SCHEMA)
    assert not mapping_eligible(inventory)
    meta = {"conversion": True}
    assert validate(inventory, SCHEMA, meta)[0]["code"] == "empty_input"
    rows.insert(0, row)
    source = row["trace"][0]["inputs"][0]
    source["item_id"] = "rate"
    assert not validate(inventory, SCHEMA, meta)
    assert mapping_eligible(inventory) == ["I1"]
    for key, value in (
        ("unit", "kg"),
        ("quantity", 12),
        ("item_id", "missing"),
        ("observation", "rate"),
    ):
        row["trace"][0]["inputs"][0] = {**source, key: value}
        assert validate(inventory, SCHEMA)
    row["trace"][0]["inputs"][0] = source
    param.update(state="unknown", reason="未定", quantity=None)
    assert validate(inventory, SCHEMA)[0]["code"] == "reference"


def test_circular_item_references_are_not_calculations(inventory):
    rows = inventory["data"]["items"]
    row = rows[0]
    for chain in (["I1"], ["I1", "I2", "I3"]):
        rows.clear()
        for i, name in enumerate(chain):
            link = dict(name="x", item_id=chain[i - 1], quantity=12, unit="kg")
            trace = dict(row["trace"][0], inputs=[link], formula="x")
            rows.append(dict(row, id=name, trace=[trace]))
        assert validate(inventory, SCHEMA)[0]["code"] == "cycle"


def test_reference_to_unrounded_input_requires_same_calculation_and_unit(inventory):
    rows = inventory["data"]["items"]
    row = rows[0]
    receipt = "calc_" + "a" * 24
    trace = dict(
        row["trace"][0], formula="24004 / 1000", inputs=[], calculation_id=receipt
    )
    rows.append(dict(row, id="upstream", quantity=24, trace=[trace]))
    link = row["trace"][0]["inputs"][0]
    link.update(unit="kg", quantity=24.004, item_id="upstream")
    assert validate(inventory, SCHEMA)[0]["code"] == "adoption"
    link.update(calculation_id=receipt)
    assert not validate(inventory, SCHEMA)  # Receipt contents are checked by the host.
    for other in (receipt, "calc_" + "b" * 24):
        rows[1]["trace"] = [trace, dict(trace, calculation_id=other)]
        assert validate(inventory, SCHEMA)[0]["code"] == "maxContains"
    rows[1]["trace"] = [trace]
    link["unit"] = "g"
    assert validate(inventory, SCHEMA)[0]["code"] == "adoption"
    link.update(unit="kg", calculation_id="calc_" + "b" * 24)
    assert validate(inventory, SCHEMA)[0]["code"] == "reference"
    link["calculation_id"] = receipt
    for change in (
        dict(fields=["name"]),
        dict(origin="tool"),
        dict(calculation_id="calc_abc"),
    ):
        rows[1]["trace"] = [{**trace, **change}]
        assert validate(inventory, SCHEMA)
    rows[1]["trace"] = [trace]
    del trace["calculation_id"]
    del link["calculation_id"]
    link["quantity"] = 24
    assert validate(inventory, SCHEMA)[0]["code"] == "minItems"


def test_observation_proposal_is_separate_from_adoption(inventory):
    row = inventory["data"]["items"][0]
    entry = _reading()
    row["trace"] = [entry]
    meta = {"source_ids": ["source"]}
    assert not validate(inventory, SCHEMA, meta)
    change = dict(
        value=15, actor="editor", reason="核对台账更正记录", decision="proposed"
    )
    entry["correction"] = change
    for decision in ("proposed", "rejected"):
        change["decision"] = decision
        row["quantity"] = 12
        assert not validate(inventory, SCHEMA, meta)
        row["quantity"] = 15
        assert validate(inventory, SCHEMA, meta)[0]["code"] == "adoption"
    change["decision"] = "adopted"
    assert not validate(inventory, SCHEMA, meta)
    assert entry["raw"] == {"value": 12, "unit": "kg"}
    for k, v in [
        ("reason", " "),
        ("actor", ""),
        ("value", float("inf")),
        ("value", "15"),
        ("decision", "verified"),
        ("unit", "g"),
    ]:
        entry["correction"] = {**change, k: v}
        assert validate(inventory, SCHEMA, meta)
    entry["correction"] = change
    assert validate(inventory, SCHEMA, {"source_ids": ["another"]})
    for invalid in (
        "12 → 15 kg",
        {"value": 12},
        {"value": 12, "unit": "kg", "corrected": 15},
    ):
        entry["raw"] = invalid
        assert validate(inventory, SCHEMA, meta)


def test_calculation_references_only_selected_observations(inventory):
    row = inventory["data"]["items"][0]
    reading = _reading("daily_water")
    reading["raw"]["unit"] = "kg/d"
    reading["correction"] = dict(
        value=24, actor="editor", reason="读数已核", decision="adopted"
    )
    formula = row["trace"][0]
    row["trace"].append(reading)
    param = formula["inputs"][0]
    param["observation"] = "daily_water"
    assert not validate(inventory, SCHEMA)
    param["observation"] = "not_found"
    assert validate(inventory, SCHEMA)[0]["code"] == "reference"
    param["observation"] = "daily_water"
    reading["correction"]["decision"] = "proposed"
    assert validate(inventory, SCHEMA)[0]["code"] == "adoption"
    param["quantity"] = 12
    assert not validate(inventory, SCHEMA)
    row["trace"].append(reading)
    assert validate(inventory, SCHEMA)[0]["code"] == "duplicate"
    row["trace"].pop()
    formula["correction"] = reading["correction"]
    assert validate(inventory, SCHEMA)


def test_raw_edit_guard_also_covers_whole_document_replacement(tmp_path, inventory):
    row = inventory["data"]["items"][0]
    row["trace"] = [_reading()]
    project = Project(tmp_path, "test")
    project.start("foreground", "node", inventory)
    rev = project.read("foreground")["revision"]
    row["trace"][0]["raw"]["value"] = 15
    for path, value in [("", inventory), ("/data/items/0/trace/0/raw/value", 15)]:
        with pytest.raises(ValueError, match="correction"):
            project.edit(
                "foreground",
                "node",
                rev,
                [dict(op="replace", path=path, value=value)],
                "editor",
            )
    change = dict(value=15, actor="editor", reason="按更正表", decision="adopted")
    updated = project.edit(
        "foreground",
        "node",
        rev,
        [
            dict(op="add", path="/data/items/0/trace/0/correction", value=change),
            dict(op="replace", path="/data/items/0/quantity", value=15),
        ],
        "editor",
    )
    assert not validate(updated["data"], SCHEMA)
    assert updated["data"]["data"]["items"][0]["trace"][0]["raw"]["value"] == 12
    project.deliver(
        "foreground", "node", updated["revision"], lambda d: validate(d, SCHEMA)
    )
    assert project.version("foreground", "v1") == updated["data"]


def test_v2_mapping_is_read_only_and_revision_requires_source_recheck(
    tmp_path, inventory
):
    shutil.copytree(
        HARNESS, tmp_path / "harness", ignore=shutil.ignore_patterns("__pycache__")
    )
    project = Project(tmp_path, "test")
    inventory["type"] = "foreground@2"
    row = inventory["data"]["items"][0]
    del row["role"]
    row["trace"] = [
        dict(
            _reading(), raw="12 kg", inputs=[dict(name="water", quantity=12, unit="kg")]
        )
    ]
    previous = load_json(HARNESS / "schemas/legacy/foreground-v2.json")
    assert not validate(inventory, previous)
    project.start("foreground", "old", inventory)
    project.deliver(
        "foreground",
        "old",
        project.read("foreground")["revision"],
        lambda d: validate(d, previous),
    )
    with pytest.raises(ValueError, match="绑定"):
        Plan(workflow="mapping", input_kind="standard", inventory="v1")
    with pytest.raises(ValueError, match="父版结构"):
        resolve(
            tmp_path,
            project,
            Plan(
                workflow="foreground",
                mode="revise",
                base="v1",
                notes="改一项",
                fields={"product": "示例", "basis": "批次"},
            ),
        )
    mapping = resolve(
        tmp_path,
        project,
        Plan(workflow="mapping", notes="研究说明", fields={"database": "demo"}),
    )
    assert "inventory" not in mapping
    assert "旧版 foreground@2" not in mapping["nodes"][0]["agents"]["editor"]["prompt"]
    fresh = resolve(
        tmp_path,
        project,
        Plan(
            workflow="foreground",
            notes="研究说明",
            fields={"product": "示例", "basis": "批次"},
        ),
    )
    assert "baseline" not in fresh
    assert validate(dict(inventory, type="foreground@5"), SCHEMA)
    assert project.version("foreground", "v1") == inventory
    editor = fresh["nodes"][0]["agents"]["editor"]
    assert "原始记录" in editor["prompt"]
    assert "correction" not in editor["prompt"]
    assert "correct_item" in editor["controls"]
    assert {
        "calculation.evaluate",
        "calculation.convert",
        "file_reader.pdf_render",
    } <= set(editor["tools"])
    lookup = mapping["nodes"][0]["agents"]["search"]
    assert not any(t.startswith("calculation.") for t in lookup["tools"])
    assert "calculation." not in lookup["prompt"]
