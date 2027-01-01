"""Source-bound, one-step, same-dimension conversions for enabled editors."""

import pytest

from backend.lca.control import Control
from tests.test_foreground_actions import flow_row, narrow_editor
from tests.test_mapping_actions import ok


def editor(tmp_path):
    base = narrow_editor(tmp_path, b"batch 5 kg\nresin 965 g\nsteam 2 kWh\n")
    base.spec["agents"]["editor"]["tools"] = ["calculation.convert"]
    c = Control(base.project, base.spec, "editor", tmp_path / "editor")
    ok(c, "read")
    return c


def test_conversion_keeps_source_and_computed_quantity(tmp_path):
    c = editor(tmp_path)
    rows = [
        flow_row(value=965, unit="g", to_unit="kg"),
        flow_row(id="b", ref="S1#L3", value=2, unit="kWh", to_unit="MJ"),
    ]
    result = ok(c, "add_flows", rows=rows)
    assert ok(c, "add_flows", rows=rows)["revision"] == result["revision"]
    first, second = ok(c, "read")["data"]["data"]["items"]
    assert (first["quantity"], first["unit"]) == (0.965, "kg")
    assert (second["quantity"], second["unit"]) == (7.2, "MJ")
    source, derived = first["trace"]
    assert source["raw"] == {"value": 965, "unit": "g"}
    assert derived["inputs"][0]["observation"] == source["fields"][0]
    assert derived["inputs"][0]["quantity"] == 965
    assert derived["ref"] == source["ref"] == "s-actual#L2"
    assert derived["formula"] == "value * 0.001 / 1"
    ok(
        c,
        "set_summary",
        reference_flow=dict(name="batch", quantity=5, unit="kg"),
        coverage="complete",
        gaps=[],
    )
    assert ok(c, "validate")["valid"]


@pytest.mark.parametrize(
    "changes",
    [
        {"to_unit": "L"},
        {"to_unit": "typo"},
        {"value": 0.965, "unit": "kg"},
        {"unit": "kg", "to_unit": "g"},
        {"ref": "S1#L3"},
    ],
)
def test_conversion_checks_original_and_rolls_back(tmp_path, changes):
    c = editor(tmp_path)
    before = ok(c, "read")
    bad = flow_row(**{**dict(value=965, unit="g", to_unit="kg"), **changes})
    reply = c.call(
        "add_flows",
        rows=[flow_row(id="b", ref="S1#L3", value=2, unit="kWh", to_unit="MJ"), bad],
    )
    assert not reply["ok"], reply
    assert ok(c, "read") == before


def test_conversion_requires_mounted_operation(tmp_path):
    c = narrow_editor(tmp_path)
    ok(c, "read")
    assert not c.call("add_flows", rows=[flow_row(to_unit="g")])["ok"]
