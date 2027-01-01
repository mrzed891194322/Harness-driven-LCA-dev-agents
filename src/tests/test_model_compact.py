"""Small tool calls for the ordinary model node. No inference service or external IPC."""

from copy import deepcopy

import pytest

from backend.lca import tool_groups
from backend.lca.control import Control
from backend.lca.runtime import _prompt
from tests.test_mapping_actions import ok
from tests.test_model_node import task as task  # shared in-memory IPC fixture


def output(**kwargs):
    return dict(
        dict(
            id="finish",
            product="Product",
            source="S1",
            line=4,
            value=2,
            unit="kg",
            final=True,
        ),
        **kwargs,
    )


def meter(**kwargs):
    return dict(
        dict(
            id="finish-e",
            flow="grid",
            source="S1",
            line=2,
            value=5,
            unit="kWh",
            process="finish",
            reason="meter",
        ),
        **kwargs,
    )


def select(rid, **kwargs):
    return dict(
        dict(
            receipt=rid,
            state="matched",
            reason="meter at plant",
            basis_quote="@flow_name",
            boundary="clear",
            fulfillment="not_required",
        ),
        **kwargs,
    )


def test_short_form_two_stages(task):
    c, db, rid, _ = task
    prompt = _prompt(c.spec, "go", "editor")
    assert "meter.txt" in prompt and "read {}" not in prompt
    read = tool_groups.offered_controls(c.spec["agents"]["editor"], c.tools)["read"]
    assert "空参数读当前主稿" in read["description"]
    ok(c, "read")
    ok(c, "read", source="S1")
    ok(
        c,
        "edit",
        process=output(id="prep", product="Intermediate", value=3, line=3, final=False),
    )
    ok(c, "edit", process=output())
    ok(
        c,
        "edit",
        transfer=dict(
            id="int",
            provider="prep",
            process="finish",
            value=3,
            source="S1",
            line=3,
            unit="kg",
        ),
    )
    ok(c, "map_record", **meter(id="prep-e", process="prep", value=10, line=1))
    ok(c, "map_record", **meter())
    result = ok(c, "map_select", **select(rid, ids=["prep-e", "finish-e"]))
    assert [r["quantity"] for r in result["rows"]] == [10, 5]
    summary = ok(c, "map_summary")
    assert summary["database_status_source"] == "selected_receipts"
    assert "build_model" in summary["next"] and not db.writes
    doc = ok(c, "read")["data"]
    assert doc["reference_flow"] == dict(
        name="Product", ref="meter#L4", quantity=2, unit="kg"
    )
    assert (
        doc["links"][0]["provider"] == "prep" and doc["links"][0]["ref"] == "meter#L3"
    )
    assert ok(c, "build_model")["exchanges"] == 3
    assert ok(c, "deliver")["accepted"] and len(db.writes) == 5


def test_named_draft_is_scoped(task, tmp_path):
    c = task[0]
    assert not c.call("read", source="S1", index=True)["ok"]
    original = ok(c, "read", source="S1")
    assert c.revision is None and "{}" in original["next"]
    assert not c.call("edit", process=output())["ok"]
    assert not c.call("read", source="model", revision=999)["ok"]
    assert not c.call("read", source="model", provider_receipt_id=task[2])["ok"]
    assert c.revision is None
    assert ok(c, "read", source="model") == ok(c, "read")
    for grants in [["read_source"], ["read"], ["read_source", "edit", "read"]]:
        spec = deepcopy(c.spec)
        spec["agents"]["editor"]["controls"] = grants
        ctl = Control(c.project, spec, "editor", tmp_path)
        if "read" not in grants or "read_source" not in grants:
            assert not ctl.call("read", source="model")["ok"]
        assert not ctl.call("edit", process=output())["ok"]
        assert ctl.revision is None


def test_bound_id_takes_precedence(task, tmp_path):
    c = task[0]
    spec = deepcopy(c.spec)
    spec["key"] = "meter"
    ctl = Control(c.project, spec, "editor", tmp_path)
    assert "text" in ok(ctl, "read", source="meter")
    assert ctl.revision is None


@pytest.mark.parametrize(
    "path",
    ["/", "model", "model/", "model.processes", "processes/-", "links/-", "/gaps"],
)
def test_inspection_shorthand_does_not_grant_edits(task, path):
    c = task[0]
    ok(c, "inspect_schema", path=path)
    assert c.revision is None


@pytest.mark.parametrize(
    "bad",
    [
        dict(line=1),
        dict(value=8),
        dict(source="not-bound"),
        dict(final="yes"),
        dict(unit="kWh"),
    ],
)
def test_wrong_output_never_saved(task, bad):
    c = task[0]
    before = ok(c, "read")
    assert not c.call("edit", process=output(**bad))["ok"]
    assert ok(c, "read") == before


def test_no_silent_overwrite_or_ghost_process(task):
    c = task[0]
    ok(c, "read")
    ok(c, "edit", process=output())
    before = ok(c, "read")
    for bad in [
        dict(process=output()),
        dict(process=output(id="p2")),
        dict(process=output(), fields={"x": 1}),
        dict(
            transfer=dict(
                id="i",
                provider="none",
                process="finish",
                source="S1",
                line=3,
                value=3,
                unit="kg",
            )
        ),
    ]:
        assert not c.call("edit", **bad)["ok"]
    assert (
        "context"
        in c.call("edit", path="target", fields={"target": "product"})["error"]
    )
    assert (
        "map_record"
        in c.call(
            "edit",
            path="",
            fields={"links": [dict(kind="elementary", provider="external")]},
        )["error"]
    )
    assert ok(c, "read") == before


def test_wrong_field_does_not_create_null_row(task):
    c = task[0]
    before = ok(c, "read")
    args = meter()
    obs = {k: args.pop(k) for k in ("source", "line", "value", "unit")}
    result = c.call("map_record", **args, observations=[dict(obs, field="kWh")])
    assert not result["ok"] and "field" in result["error"]
    assert ok(c, "read") == before
    assert ok(c, "map_record", **meter())["quantity"] == 5


def test_unknown_stays_unknown_and_batch_is_atomic(task):
    c, db, rid, _ = task
    ok(c, "read")
    ok(c, "edit", process=output())
    ok(c, "map_record", **meter())
    item = meter(
        id="unknown", flow="other", line=5, unknown=True, reason="different period"
    )
    assert not c.call("map_record", **item)["ok"]
    item.pop("unit")
    item.pop("value")
    assert ok(c, "map_record", **item)["quantity"] is None
    before = ok(c, "read")
    for ids in [
        ["finish-e", "not-found"],
        ["finish-e", "unknown"],
        ["finish-e", "finish-e"],
    ]:
        assert not c.call("map_select", **select(rid, ids=ids))["ok"]
        assert ok(c, "read") == before
    ok(c, "map_select", **select(rid, id="finish-e"))
    bad = c.call("map_summary", database_status="unknown")
    assert not bad["ok"] and "省略" in bad["error"]
    res = ok(c, "map_summary")
    assert res["coverage"] == "partial" and "不调用" in res["next"]
    assert not c.call("build_model")["ok"] and not db.writes
    assert ok(c, "deliver")["accepted"]


def test_batch_rolls_back_if_second_selection_invalid(task):
    c, _, rid, _ = task
    ok(c, "read")
    ok(c, "map_record", **meter())
    ok(c, "map_record", **meter(id="x", line=1, value=10))
    ok(c, "map_select", **select(rid, id="x"))
    before = ok(c, "read")
    assert not c.call("map_select", **select(rid, ids=["finish-e", "x"]))["ok"]
    assert ok(c, "read") == before


def test_plan_inspection_and_short_page_guide(task):
    c = task[0]
    assert "{}" in ok(c, "validate")["next"]
    view = ok(c, "inspect_schema", path="/target")["schema"]
    assert view["path"] == "/context/target" and view["writable"] is False
    page = ok(c, "read", source="model", limit=3)
    assert page["next_offset"] == 3 and "{}" in page["next"]
    assert "edit(process" in ok(c, "validate")["next"]


def test_flat_value_requires_original_dimension(task):
    c = task[0]
    before = ok(c, "read")
    result = c.call("map_record", **meter(unit="kg"))
    assert not result["ok"] and "量纲" in result["error"]
    assert ok(c, "read") == before


def test_guard_model_blocks_raw_edit_into_data_items_and_uuid_process_id(task):
    c = task[0]
    ok(c, "read")
    before = ok(c, "read")
    forged = dict(
        op="add",
        path="/data/items/-",
        value=dict(
            id="HT-elec",
            flow="electricity",
            quantity=5,
            unit="kWh",
            state="matched",
            reason="forged",
            candidates=[],
            trace=[],
            process="finish",
            selected="x",
            adoption=dict(status="ready", basis="matched"),
        ),
    )
    blocked = c.call("edit", changes=[forged])
    assert not blocked["ok"]
    assert "mapping.record" in blocked["error"] or "map_record" in blocked["error"]
    assert ok(c, "read") == before
    uid = "be274628-ee19-4171-9e9f-c43690a551cd"
    bad_process = c.call("edit", process=output(id=uid))
    assert not bad_process["ok"]
    assert "UUID" in bad_process["error"] or "工序代号" in bad_process["error"]
    ok(c, "edit", process=output())
    bad_map = c.call("map_record", **meter(process=uid))
    assert not bad_map["ok"]
    assert "UUID" in bad_map["error"] or "工序代号" in bad_map["error"]


def test_map_record_deduplicates_identical_observations_and_pinpoints_missing_unit_in_rows(
    task,
):
    c = task[0]
    ok(c, "read")
    ok(c, "edit", process=output())
    row = meter()
    obs = {k: row[k] for k in ("source", "line", "value", "unit")}
    saved = ok(c, "map_record", **row, observations=[obs])
    assert saved["quantity"] == 5
    conflict = c.call(
        "map_record",
        **meter(id="other", line=1, value=10),
        observations=[dict(source="S1", line=1, value=9, unit="kWh")],
    )
    assert not conflict["ok"]
    assert "observations" in conflict["error"]
    missing = meter(id="m-elec", value=29)
    del missing["unit"]
    unknown = meter(id="m-gas", flow="gas", line=5, unknown=True, reason="not metered")
    del unknown["value"], unknown["unit"]
    batch = c.call(
        "map_record",
        rows=[
            dict(missing, reason="meter"),
            unknown,
        ],
    )
    assert not batch["ok"]
    assert "rows[0]" in batch["error"]
    assert "unit" in batch["error"]
    assert "unknown=true" in batch["error"]


def test_map_record_rows_schema_orders_value_before_unit_and_guides_state_removal(
    task,
):
    c, _, rid, _ = task
    props = c.tools["map_record"]["inputSchema"]["properties"]["rows"]["items"][
        "properties"
    ]
    keys = list(props)
    assert keys.index("value") + 1 == keys.index("unit")
    assert props["unit"].get("description")
    assert props["state"].get("description")
    assert props["unknown"].get("description")
    ok(c, "read")
    ok(c, "edit", process=output())
    before = ok(c, "read")
    rows = [meter(), meter(id="extra", line=1, value=10)]
    for row in rows:
        row.pop("reason")
    rows[0]["state"] = "pending"
    picked = select(rid)
    picked.pop("basis_quote")
    reply = c.call("map_record", rows=rows, choice=picked)
    assert not reply["ok"]
    assert "state" in reply["error"]
    assert "删去" in reply["error"] or "省略" in reply["error"]
    assert ok(c, "read") == before
