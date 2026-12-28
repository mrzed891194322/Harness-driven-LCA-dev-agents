"""Synthetic data only. A valid document can still need scientific review."""

import json
import shutil
from pathlib import Path

import pytest

from backend.lca.definitions import Catalog, validate
from backend.lca.planning import Plan, resolve
from backend.lca.storage import Project, load_json

HARNESS = Path(__file__).resolve().parents[2] / "harness"
SCHEMA = load_json(HARNESS / "schemas/foreground.json")


@pytest.fixture
def inventory():
    return {
        "id": "inventory",
        "type": "foreground@2",
        "context": {"product": "试验件"},
        "coverage": "complete",
        "gaps": [],
        "reference_flow": {"name": "成品", "quantity": 3, "unit": "件"},
        "data": {
            "items": [
                {
                    "id": "I1",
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
    task = resolve(
        tmp_path,
        p,
        Plan(
            workflow="mapping",
            input_kind="standard",
            inventory="v1",
            fields={"database": "trial"},
        ),
    )
    assert task["inventory"] == inventory
    assert "旧版 foreground@1" in task["nodes"][0]["agents"]["editor"]["prompt"]
    change = resolve(
        tmp_path,
        p,
        Plan(
            workflow="foreground",
            input_kind="standard",
            mode="revise",
            base="v1",
            fields={"product": "产品", "basis": "按件"},
        ),
    )
    draft = change["baseline"]
    assert draft["type"] == "foreground@2"
    assert draft["data"]["items"][0]["trace"][0]["review"] == "pending"
    assert validate(draft, SCHEMA)  # Cannot claim completion by changing only the tag.
    assert p.version("foreground", "v1") == inventory
    assert "legacy" not in Catalog(tmp_path).schemas


def test_foreground_schema_fits_one_mcp_response():
    assert (
        len(json.dumps({"ok": True, "schema": SCHEMA}, ensure_ascii=False).encode())
        < 16 * 1024
    )
