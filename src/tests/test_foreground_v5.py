"""Grouped inventory scope is independent of row order, names and calculation inputs."""

import shutil
from copy import deepcopy

import pytest

from backend.lca.definitions import mapping_eligible, validate
from backend.lca.planning import Plan, resolve
from backend.lca.runner import Runner
from backend.lca.schema_fields import describe
from backend.lca.storage import Project, load_json
from tests.test_lca_contract import HARNESS, SCHEMA
from tests.test_lca_workflow import client, doc, execute, plan, record, revise, upload

pytest_plugins = ["tests.test_lca_workflow"]


def _row(key, amount, role, unit="kg", **fields):
    row = dict(
        record("source"), id=key, role=role, quantity=amount, unit=unit, **fields
    )
    row["trace"][0].update(ref="source#" + key, raw=dict(value=amount, unit=unit))
    return row


def _derived(*rows):
    return dict(
        origin="derived",
        actor="editor",
        fields=["quantity"],
        ref="source#table",
        inputs=[
            dict(name=r["id"], item_id=r["id"], quantity=r["quantity"], unit=r["unit"])
            for r in rows
        ],
        formula=" + ".join(r["id"] for r in rows),
    )


def test_nested_choices_do_not_double_count_or_reorder():
    data = doc("source")
    top = _row("all", 100, "total", map_as="total")
    branch = _row("sub", 60, "total", parent_id="all", map_as="components")
    x = _row("x", 36, "component", parent_id="sub")
    y = _row("y", 24, "component", parent_id="sub")
    z = _row("z", 40, "component", parent_id="all")
    # A parent may depend on its children without creating a calculation cycle.
    branch["trace"] = [_derived(x, y)]
    top["trace"] = [_derived(branch, z)]
    data["data"]["items"] = [x, z, top, y, branch, _row("loose", 1, "flow")]
    for upper, lower, selected in (
        ("total", "components", ["all"]),
        ("total", "total", ["all"]),
        ("components", "total", ["z", "sub"]),
        ("components", "components", ["x", "z", "y"]),
    ):
        top["map_as"], branch["map_as"] = upper, lower
        assert not validate(data, SCHEMA)
        assert mapping_eligible(data) == [*selected, "loose"]


@pytest.mark.parametrize(
    "parent,code",
    [("missing", "reference"), ("I17", "reference"), ("b", "cycle"), ("a", "cycle")],
)
def test_invalid_group_is_rejected_even_when_collapsed(parent, code):
    data = doc("source")
    data["data"]["items"].extend(
        [
            _row("a", 1, "total", map_as="total", parent_id=parent),
            _row("b", 1, "total", map_as="total", parent_id="a"),
        ]
    )
    assert validate(data, SCHEMA)[0]["code"] == code


def test_exchange_observation_keeps_direction_and_is_only_a_calculation_input():
    data = doc("source")
    raw = _row("rate", 60, "observation", "kg/d", basis="原始日读数")
    rows = data["data"]["items"] = [raw]
    assert not validate(data, SCHEMA)
    assert not mapping_eligible(data)
    assert validate(data, SCHEMA, {"conversion": True})[0]["code"] == "empty_input"
    converted = _row("delivery", 20, "flow")
    trace = _derived(raw)
    trace["inputs"].append(dict(name="output", quantity=3, unit="m³/d"))
    trace["formula"] = "rate / output"
    converted["trace"] = [trace]
    rows.append(converted)
    assert not validate(data, SCHEMA, {"conversion": True})
    assert mapping_eligible(data) == ["delivery"]
    raw["role"] = "flow"
    assert validate(data, SCHEMA)[0]["path"].endswith("/unit")
    raw["role"] = "observation"
    del raw["direction"]
    assert validate(data, SCHEMA)


def test_period_labels_and_units_do_not_decide_the_delivery_scope():
    data = doc("source")
    annual = _row("year", 5000, "observation", basis="年度台账")
    data["data"]["items"].append(annual)
    assert not validate(data, SCHEMA)
    assert mapping_eligible(data) == ["I17"]
    data["reference_flow"]["quantity"] = 250
    data["context"]["basis"] = "全年交付"
    annual["role"] = "flow"
    data["data"]["items"] = [annual]
    assert not validate(data, SCHEMA)
    assert mapping_eligible(data) == ["year"]


def test_schema_editor_only_allows_parent_for_totals_and_components():
    data = doc("source")
    for role in ("total", "component", "observation", "parameter", "flow"):
        info = describe(SCHEMA, data, "/data/items/-", {"role": role})
        parent = info["fields"]["parent_id"]
        assert parent.get("forbidden", False) == (role not in ("total", "component"))
        assert ("parent_id" in info["missing"]) == (role == "component")


def test_resume_frozen_v4_then_map_and_revise_without_upgrading_history(root):
    schema = root / "harness/schemas/foreground.json"
    legacy = HARNESS / "schemas/legacy/foreground-v4.json"
    shutil.copyfile(legacy, schema)

    def driver(name, prompt, call):
        draft = call("read")["data"]
        assert draft["type"] == "foreground@4"
        if not draft["data"]["items"]:
            revise(call, old)
            assert call("pause", reason="确认基准")["ok"]
        else:
            assert draft == old
            assert call("deliver")["ok"]

    api = client(root, driver)
    sid = upload(api, b"20 kg")
    old = dict(doc(sid), type="foreground@4")
    old["data"]["items"] = [
        dict(record(sid), id="g", role="total", map_as="components"),
        dict(record(sid), id="l", role="component", parent_id="g"),
    ]
    assert execute(api, plan(sid))["status"] == "waiting_input"
    shutil.copyfile(HARNESS / "schemas/foreground.json", schema)
    resumed = Runner(root, "case", driver=driver).launch(notes="确认", background=False)
    assert resumed["status"] == "committed", resumed
    p = Project(root, "case")
    with pytest.raises(ValueError, match="绑定"):
        Plan(workflow="mapping", input_kind="standard", inventory="v1")
    with pytest.raises(ValueError, match="父版结构"):
        resolve(
            root,
            p,
            Plan(
                workflow="foreground",
                mode="revise",
                base="v1",
                notes="改一项",
                fields={"product": "污泥", "basis": "per m³"},
            ),
        )
    normal = resolve(
        root,
        p,
        Plan(workflow="mapping", source_ids=[sid], fields={"database": "trial"}),
    )
    assert {"inventory", "baseline", "inherited"}.isdisjoint(normal)
    assert mapping_eligible(p.version("foreground", "v1")) == ["l"]
    draft = dict(deepcopy(old), type="foreground@5")
    draft["data"]["items"][1].update(role="total", map_as="total")
    assert not validate(draft, SCHEMA)
    assert validate(dict(draft, type="foreground@4"), load_json(legacy))
    assert p.version("foreground", "v1") == old
