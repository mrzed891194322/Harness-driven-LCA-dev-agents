"""Source-bound mapping operations and release checks, with in-memory receipts."""

from copy import deepcopy
from uuid import uuid4

import pytest

from backend.lca import mapping_receipts
from backend.lca.control import Control
from backend.lca.storage import atomic_json, load_json
from tests.test_mapping_actions import ok
from tests.test_model_compact import meter, output, select
from tests.test_model_node import task as task


def choice(rid, **fields):
    value = select(rid)
    value.pop("basis_quote")
    return {**value, **fields}


def pair():
    rows = [meter(), meter(id="extra", line=1, value=10)]
    for r in rows:
        del r["reason"]
    return rows


def test_atomic_batch_replay_and_build_without_manual_summary(task):
    c, db, rid, _ = task
    ok(c, "read")
    ok(c, "edit", process=output())
    args = dict(rows=pair(), choice=choice(rid))
    before = ok(c, "read")
    result = ok(c, "map_record", **args)
    assert result["revision"] == before["revision"] + 1
    assert result["coverage"] == "complete" and result["ready"] == 2
    assert [r["quantity"] for r in result["rows"]] == [5, 10]
    assert ok(c, "map_record", **args) == result
    assert not db.writes
    doc = ok(c, "read")["data"]
    rows = doc["data"]["items"]
    assert [r["trace"][0]["ref"] for r in rows] == ["meter#L2", "meter#L1"]
    assert all(r["adoption"]["basis_quote"] == "kWh" for r in rows)
    assert not doc["gaps"] and "auto_gaps" not in doc
    assert ok(c, "build_model")["exchanges"] == 2
    assert len(ok(c, "deliver")["receipt"]["accounting"]) == 2
    assert len(db.writes) == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "finish-e"},
        {"value": 100},
        {"flow": f" {uuid4()} "},
        {"exchange": "waste"},
        {"unknown": True},
        {"state": "excluded"},
        {"state": "pending"},
        {"line": 2, "value": 5},
    ],
)
def test_conflict_or_invalid_batch_keeps_original_draft(task, bad):
    c, db, rid, _ = task
    before = ok(c, "read")
    rows = pair()
    rows[1].update(bad)
    reply = c.call("map_record", rows=rows, choice=choice(rid))
    assert not reply["ok"]
    if bad == {"value": 100}:
        assert "extra" in reply["error"]
    assert ok(c, "read") == before and not db.writes


def test_single_choice_requires_explicit_replacement_and_does_not_guess_scope(task):
    c, _, rid, _ = task
    before = ok(c, "read")
    assert not c.call(
        "map_record", **meter(), choice=choice(rid, fulfillment="included")
    )["ok"]
    assert ok(c, "read") == before
    args = dict(**meter(), choice=choice(rid))
    first = ok(c, "map_record", **args)
    assert ok(c, "map_record", **args) == first
    trace = ok(c, "read")["data"]["data"]["items"][0]["trace"]
    assert [t["reason"] for t in trace] == ["meter", "meter at plant"]
    assert not c.call("map_record", **meter(reason="changed"), choice=choice(rid))["ok"]
    failed = c.call("map_record", **meter(value=10, line=1), choice=choice(rid))
    assert not failed["ok"] and "replace" in failed["error"]
    assert ok(c, "read")["revision"] == first["revision"]
    out = ok(
        c, "map_record", **meter(value=10, line=1), choice=choice(rid), replace=True
    )
    assert out["revision"] == first["revision"] + 1 and out["quantity"] == 10


def test_gap_refresh_follows_row_status_and_preserves_manual_entries(task):
    c, _, rid, _ = task
    ok(c, "read")
    item = ok(c, "map_record", **meter())
    assert item["coverage"] == "partial" and "mapping.select" in item["tips"]
    ok(c, "map_summary", gaps=["manual"])
    held = ok(c, "map_select", id="finish-e", **choice(rid, state="proxy"))
    assert held["status"] == "held" and "basis_quote" in held["tips"]
    doc = ok(c, "read")["data"]
    assert len(doc["auto_gaps"]) == 1 and doc["gaps"] == ["manual", *doc["auto_gaps"]]
    result = ok(c, "map_select", id="finish-e", replace=True, **choice(rid))
    assert result["ready"] == 1 and result["coverage"] == "partial"
    assert ok(c, "read")["data"]["gaps"] == ["manual"]
    assert ok(c, "map_summary", gaps=[])["coverage"] == "complete"


def test_direct_edit_and_whole_document_patch_cannot_forge_automatic_ownership(task):
    c, _, rid, _ = task
    ok(c, "read")
    ok(c, "map_record", **meter())
    before = ok(c, "read")
    doc = before["data"]
    for patch in [
        {"op": "replace", "path": "/auto_gaps", "value": ["manual"]},
        {"op": "replace", "path": "", "value": dict(doc, auto_gaps=["manual"])},
    ]:
        assert not c.call("edit", changes=[patch])["ok"]
        assert ok(c, "read") == before
    ok(c, "edit", path="", fields={"gaps": ["manual"]})
    assert "auto_gaps" not in ok(c, "read")["data"]
    ok(c, "map_select", id="finish-e", **choice(rid))
    assert ok(c, "read")["data"]["gaps"] == ["manual"]


def test_manual_gap_identical_to_earlier_auto_line_survives(task):
    c, _, rid, _ = task
    ok(c, "read")
    ok(c, "map_record", **meter())
    gaps = ok(c, "read")["data"]["gaps"]
    ok(c, "map_summary", gaps=gaps)
    ok(c, "map_select", id="finish-e", **choice(rid))
    assert ok(c, "read")["data"]["gaps"] == gaps


@pytest.mark.parametrize("missing", ["map_select", "read_receipt"])
def test_combined_call_never_grants_selection_or_receipt_access(
    task, tmp_path, missing
):
    c, _, rid, _ = task
    spec = deepcopy(c.spec)
    spec["agents"]["editor"]["controls"].remove(missing)
    restricted = Control(c.project, spec, "editor", tmp_path)
    assert "choice" not in restricted.tools["map_record"]["inputSchema"]["properties"]
    assert (
        restricted.call("map_record", **meter(), choice=choice(rid)) == Control.denied()
    )
    assert ok(c, "read")["data"]["data"]["items"] == []


def test_no_summary_permission_no_automatic_summary(task, tmp_path):
    c, _, rid, _ = task
    spec = deepcopy(c.spec)
    spec["agents"]["editor"]["controls"].remove("map_summary")
    restricted = Control(c.project, spec, "editor", tmp_path)
    result = ok(restricted, "map_record", **meter())
    assert "coverage" not in result
    assert "auto_gaps" not in ok(c, "read")["data"]


def test_no_database_id_as_flow_name_or_unknown_reference(task):
    c, db, _, _ = task
    bad = c.call("map_record", **meter(flow=db.power["provider"]))
    assert not bad["ok"] and "flow" in bad["error"]
    item = meter(line=5, flow="other", unknown=True)
    del item["value"], item["unit"]
    pending = ok(c, "map_record", **item)
    assert "缺本批量" in pending["tips"]
    assert not c.call("map_summary", gaps=[])["ok"]
    ok(c, "read")
    result = ok(c, "map_summary", gaps=[])
    assert result["coverage"] == "partial" and item["id"] in result["tips"]
    assert not c.call("build_model")["ok"] and not db.writes


def plan_limit(c, **fields):
    c.spec["metadata"]["plan_fields"].update(fields)
    doc = c.project.read("model")
    c.project.edit(
        "model",
        c.spec["owner"],
        doc["revision"],
        [
            dict(
                op="replace",
                path="/context",
                value={**doc["data"]["context"], **fields},
            )
        ],
    )
    ok(c, "read")


@pytest.mark.parametrize(
    "field, expected",
    [
        ("provider_location", "West"),
        ("provider_name_prefix", "District supply"),
    ],
)
def test_purchase_constraints_block_receipt_conflicts_before_write(
    task, field, expected
):
    c, db, rid, _ = task
    plan_limit(c, **{field: expected})
    before = ok(c, "read")
    failed = c.call("map_record", rows=pair(), choice=choice(rid))
    assert not failed["ok"] and expected in failed["error"]
    assert ok(c, "read") == before and not db.writes
    ok(c, "map_record", **meter())
    held = ok(c, "map_select", id="finish-e", hold=True, **choice(rid))
    assert held["status"] == "held"
    assert not c.call("build_model")["ok"] and not db.writes


@pytest.mark.parametrize("place", ["", "West", "WE", "place-code"])
def test_purchase_constraints_use_receipt_and_recheck_before_build(task, place):
    c, db, rid, _ = task
    path = mapping_receipts.directory(c.project, "trial") / (rid + ".json")
    rec = dict(load_json(path), location=dict(name="West", id="place-code", code="we"))
    atomic_json(path, rec)
    plan_limit(c, provider_location=place, provider_name_prefix="SuP")
    ok(c, "edit", process=output())
    assert ok(c, "map_record", **meter(), choice=choice(rid))["coverage"] == "complete"
    ok(c, "read")
    atomic_json(path, dict(rec, process_name="Wrong provider"))
    assert not c.call("build_model")["ok"] and not db.writes
