"""Evidence-preserving conveniences for the compact mapping tools."""

import pytest

from backend.lca import mapping_receipts
from backend.lca.storage import atomic_json, load_json
from tests.test_mapping_actions import ALT, PRIMARY, make, ok

pytest_plugins = ["tests.test_mapping_actions"]


@pytest.fixture
def author(editor, tmp_path):
    spec = editor.spec
    spec["agents"]["editor"].update(
        mapping_tools="compact", tools=["calculation.convert"]
    )
    spec["agents"]["search"].update(mapping_tools="candidates", write=False)
    c = make(editor.project, spec, tmp_path, "editor")
    ok(c, "read")
    return c


def record(c):
    ok(
        c,
        "map_record",
        id="filled",
        flow="jar contents",
        observations=[dict(source="S1", line=2, value=13, unit="kg")],
        reason="weighed",
    )


def choose(**extra):
    return dict(
        dict(
            id="filled",
            receipt=PRIMARY,
            reason="net mass after sorting",
            state="proxy",
            basis_field="flow_description",
            fulfillment="included",
            boundary="clear",
            scope_field="process_description",
        ),
        **extra,
    )


def test_offer_does_not_guess_or_create_rows(author, tmp_path):
    search = make(author.project, author.spec, tmp_path, "search")
    offer = dict(id="1", receipt=PRIMARY, reason="checked mass basis")
    empty = ok(search, "read")
    reply = search.call("map_candidates", **offer)
    assert not reply["ok"] and reply["choices"] == [] and "send" in reply["error"]
    assert ok(search, "read") == empty
    record(author)
    before = ok(search, "read")
    for key in ("1", "jar contents", "plant"):
        reply = search.call("map_candidates", **{**offer, "id": key})
        assert reply["code"] == "mapping_row_missing"
        assert reply["choices"] == [dict(id="filled", flow="jar contents")]
    assert ok(search, "read") == before
    offer["id"] = "filled"
    assert not search.call(
        "map_candidates",
        **offer,
        alternatives=[dict(receipt=ALT, reason="alternative")],
    )["ok"]
    assert not search.call("map_candidates", **offer, state="matched")["ok"]
    assert ok(search, "map_candidates", **offer)["candidate_count"] == 1
    ok(author, "read")
    result = ok(author, "map_summary")
    assert result["database_status"] == "unknown" and result["ready"] == 0
    assert ok(author, "deliver")["receipt"]["accounting"] == []


def test_unique_bound_row_by_actual_inventory_id_only(author, tmp_path):
    author.spec["inputs"]["inventory"] = {
        "data": {
            "items": [
                dict(id=k, quantity=7, unit="kg", flow="jar contents", state="known")
                for k in ["p", "q"]
            ]
        }
    }
    c = make(author.project, author.spec, tmp_path, "editor")
    ok(c, "read")
    assert ok(c, "map_record", inventory_id="p", reason="input")["id"] == "p"
    ok(c, "map_record", id="other", inventory_id="q", reason="other input")
    before = ok(c, "read")
    assert not c.call("map_record", id="duplicate", inventory_id="q", reason="input")[
        "ok"
    ]
    assert not c.call("map_candidates", id="q", receipt=PRIMARY, reason="offer")["ok"]
    assert not c.call(
        "map_candidates", id="p", inventory_id="q", receipt=PRIMARY, reason="offer"
    )["ok"]
    assert ok(c, "read") == before
    ok(c, "map_candidates", inventory_id="q", receipt=PRIMARY, reason="offer")
    args = choose(inventory_id="q")
    del args["id"]
    assert ok(c, "map_select", **args)["id"] == "other"
    assert ok(c, "map_defer", inventory_id="p", reason="unverified")["id"] == "p"
    ok(c, "map_summary")
    assert [x["id"] for x in ok(c, "deliver")["receipt"]["accounting"]] == ["other"]


def test_citation_fields_and_status_from_verified_receipts(author):
    record(author)
    assert ok(author, "map_select", **choose())["status"] == "ready"
    before = ok(author, "read")
    assert before["data"]["context"]["database_status"] == "unknown"
    a = before["data"]["data"]["items"][0]["adoption"]
    assert a["basis_quote"] == "net output"
    assert a["scope_quote"] == "Includes final sorting."
    for status in ["unknown", "mismatch", "unavailable"]:
        assert not author.call("map_summary", database_status=status)["ok"]
        assert ok(author, "read") == before
    result = ok(author, "map_summary")
    assert result["database_status_source"] == "selected_receipts"
    assert (
        result["database_status"] == "available" and "另核" in result["database_notice"]
    )
    assert ok(author, "read")["data"]["context"] == {"database_status": "available"}
    assert ok(author, "deliver")["receipt"]["accounting"][0]["quantity"] == 13


@pytest.mark.parametrize("status", ["mismatch", "unavailable"])
def test_summary_does_not_replace_earlier_negative_status(author, status):
    record(author)
    ok(author, "map_select", **choose())
    ok(author, "edit", path="context", fields={"database_status": status})
    before = ok(author, "read")
    assert not author.call("map_summary")["ok"]
    assert ok(author, "read") == before


@pytest.mark.parametrize("change", ["other_run", "failed", "altered"])
def test_missing_or_invalid_receipt_does_not_imply_availability(author, change):
    record(author)
    ok(author, "map_select", **choose())
    before = ok(author, "read")
    path = mapping_receipts.directory(author.project, "trial") / (PRIMARY + ".json")
    if change == "other_run":
        folder = mapping_receipts.directory(author.project, "other")
        folder.mkdir(parents=True)
        path.rename(folder / path.name)
    else:
        data = load_json(path)
        if change == "failed":
            data["ok"] = False
        else:
            data["flow_id"] = "different"
        atomic_json(path, data)
    response = author.call("map_summary")
    assert not response["ok"] and "id=filled" in response["error"]
    assert ok(author, "read") == before


def test_missing_duplicate_or_irrelevant_quote_does_not_decide_for_author(author):
    record(author)
    before = ok(author, "read")
    for invalid in [
        dict(basis_quote="net output"),
        dict(scope_quote="sorting"),
        dict(fulfillment="separate"),
        dict(fulfillment="not_required"),
        dict(scope_field="flow_name"),
        dict(basis_field="reference_description"),
        dict(covered_by="x"),
    ]:
        assert not author.call("map_select", **choose(**invalid))["ok"]
    path = mapping_receipts.directory(author.project, "trial") / (PRIMARY + ".json")
    atomic_json(path, {**load_json(path), "process_description_truncated": True})
    assert not author.call("map_select", **choose())["ok"]
    assert ok(author, "read") == before
    choice = choose()
    del choice["basis_field"]
    del choice["scope_field"]
    choice.update(scope_quote="final sorting")
    assert ok(author, "map_select", **choice)["status"] == "held"
    assert ok(author, "map_summary")["database_status"] == "unknown"
    assert not ok(author, "deliver")["receipt"]["accounting"]


def test_unresolved_scope_cannot_trigger_unnecessary_conversion(author):
    record(author)
    args = choose(receipt=ALT, basis_field="flow_name", fulfillment="unknown")
    del args["scope_field"]
    result = ok(author, "map_select", **args)
    assert result["status"] == "held" and not result["conversion"]
    ok(author, "map_summary")
    assert not ok(author, "deliver")["receipt"]["accounting"]


def test_no_data_requires_bound_evidence_and_never_fabricates_a_basis(author):
    before = ok(author, "read")
    for evidence in (["S1"], ["S7#missing"], ["S1#"]):
        assert not author.call(
            "map_summary", no_data=True, gaps=["outside scope"], evidence=evidence
        )["ok"]
        assert ok(author, "read") == before
    detail = "#checked every entry, no fuel receipts"
    valid = dict(no_data=True, gaps=["outside scope"], evidence=["S1" + detail])
    invalid = author.call(
        "map_summary",
        **valid,
        reference_flow=dict(
            name="fuel", observation=dict(source="S1", line=1, field="note")
        ),
    )
    assert not invalid["ok"] and "单位" in invalid["error"]
    assert ok(author, "map_summary", **valid)["database_status"] == "unknown"
    doc = ok(author, "read")["data"]
    assert doc["evidence"] == ["src" + detail] and "reference_flow" not in doc
    assert not ok(author, "deliver")["receipt"]["accounting"]
