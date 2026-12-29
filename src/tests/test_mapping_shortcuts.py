"""Evidence-preserving conveniences for the compact mapping tools."""

import pytest

from backend.lca import mapping_receipts
from backend.lca.mapping import check_receipt_placement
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
            basis_quote="@flow_description",
            fulfillment="included",
            boundary="clear",
            scope_quote="@process_description",
        ),
        **extra,
    )


def test_offer_does_not_guess_or_create_rows(author, tmp_path):
    search = make(author.project, author.spec, tmp_path, "search")
    offer = dict(id="1", receipt=PRIMARY, reason="checked mass basis")
    empty = ok(search, "read")
    reply = search.call("map_candidates", **offer)
    assert not reply["ok"] and reply["error"] == "未找到映射行，请核对行 ID。"
    assert ok(search, "read") == empty
    record(author)
    before = ok(search, "read")
    for key in ("1", "jar contents", "plant"):
        reply = search.call("map_candidates", **{**offer, "id": key})
        assert reply["code"] == "mapping_row_missing"
        assert (
            reply["error"] == "未找到映射行，请核对行 ID。" and "choices" not in reply
        )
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


def test_conflicting_mapping_arguments_use_the_schema_error_code(author):
    before = ok(author, "read")
    bad = author.call("map_candidates", id="filled", receipt=PRIMARY)
    assert bad["code"] == "invalid_arguments"
    bad = author.call(
        "map_record",
        id="meter",
        flow="heat",
        observations=[dict(source="S2", cell="Utility!C4", value=36, unit="MJ")],
        reason="metered",
    )
    assert bad["code"] == "invalid_arguments"
    assert ok(author, "read") == before
    record(author)
    args = choose()
    del args["scope_quote"]
    assert author.call("map_select", **args)["code"] == "invalid_arguments"


def test_repeated_offer_keeps_revision_and_checks_write_access(author):
    record(author)
    offer = dict(id="filled", receipt=PRIMARY, reason="possible")
    first = ok(author, "map_candidates", **offer)
    assert ok(author, "map_candidates", **offer) == first
    offer["reason"] = "verified basis"
    revised = ok(author, "map_candidates", **offer)
    assert revised["revision"] == first["revision"] + 1
    assert revised["candidate_count"] == 1
    current = ok(author, "read")
    assert (
        current["data"]["data"]["items"][0]["candidates"][0]["reason"]
        == offer["reason"]
    )
    # Simulate an identical draft already committed between read and locked edit.
    patch = [dict(op="replace", path="", value=current["data"])]
    key, owner = author.spec["key"], author.spec["owner"]
    with pytest.raises(ValueError, match="stale revision"):
        author.project.edit(key, owner, first["revision"], patch, skip_unchanged=True)
    with pytest.raises(ValueError, match="no longer owns"):
        author.project.edit(
            key, "another", revised["revision"], patch, skip_unchanged=True
        )
    assert ok(author, "read") == current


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
    assert (
        c.call(
            "map_candidates", id="p", inventory_id="q", receipt=PRIMARY, reason="offer"
        )["code"]
        == "invalid_arguments"
    )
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
    result = ok(author, "map_select", **choose())
    assert result["status"] == "ready" and result["candidate_count"] == 1
    before = ok(author, "read")
    assert before["data"]["context"]["database_status"] == "unknown"
    a = before["data"]["data"]["items"][0]["adoption"]
    assert a["basis_reason"] == a["boundary_reason"] == choose()["reason"]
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
    assert "mapping_warnings" not in ok(author, "validate")
    path = mapping_receipts.directory(author.project, "trial") / (PRIMARY + ".json")
    atomic_json(path, {**load_json(path), "process_description_truncated": True})
    preflight = ok(author, "validate")
    (warning,) = preflight["mapping_warnings"]
    assert preflight["valid"] and warning["code"] == "scope_truncated"
    assert warning["path"] == "/data/items/0/adoption/scope_quote"
    receipt = ok(author, "deliver")["receipt"]
    assert receipt["accounting"][0]["quantity"] == 13
    assert receipt["mapping_warnings"] == [warning]


@pytest.mark.parametrize(
    "source,target,expected",
    [
        ("t·km", "t*km", 36),
        ("tkm", "t·km", 36),
        ("kg·km", "tkm", 0.036),
        ("t*km", "kgkm", 36000),
        ("tons", "t", None),
        ("tons*km", "tkm", None),
        ("km", "tkm", None),
        ("t", "tkm", None),
    ],
)
def test_auto_conversion_preserves_freight_dimension(author, source, target, expected):
    path = mapping_receipts.directory(author.project, "trial") / (PRIMARY + ".json")
    atomic_json(path, {**load_json(path), "unit": target})
    ok(
        author,
        "map_record",
        id="leg",
        flow="freight",
        observations=[dict(source="S2", cell="Utility!C4", unit=source)],
        reason="recorded",
    )
    before = ok(author, "read")
    result = author.call("map_select", **choose(id="leg"))
    if expected is None:
        assert not result["ok"] and "id=leg" in result["error"]
        assert result["error"].count("。") == 1
        assert ok(author, "read") == before
        return
    assert result["ok"], result
    assert result["quantity"] == 36 and result["unit"] == source
    ok(author, "map_summary")
    receipt = ok(author, "deliver")["receipt"]
    calc = receipt["calculations"][result["auto_conversion"]]
    assert calc["inputs"][0]["unit"] == source
    assert calc["quantity"] == expected and calc["unit"] == target
    assert receipt["accounting"][0]["quantity"] == expected


def test_row_validation_identifies_the_actual_target(author):
    record(author)
    ok(
        author,
        "map_record",
        id="second",
        flow="containers",
        observations=[dict(source="S1", line=3, value=3, unit="kg")],
        reason="weighed",
    )
    before = ok(author, "read")
    bad = author.call("map_select", **choose(id="second", scope_quote="not in receipt"))
    assert not bad["ok"] and "id=second" in bad["error"]
    assert bad.get("code") != "invalid_arguments"
    assert "/data/items/1/adoption/scope_quote" in bad["error"]
    assert ok(author, "read") == before


def test_misplaced_primary_receipt_rejected_before_writing(author):
    record(author)
    before = ok(author, "read")
    path = "/data/items/0/trace/0/calculation_id"
    bad = author.call(
        "edit", changes=[dict(op="add", path=path, value="calc_" + "a" * 24)]
    )
    assert not bad["ok"] and "id=filled" in bad["error"] and path in bad["error"]
    assert ok(author, "read") == before


def test_receipt_guard_allows_incomplete_traces_and_repairs():
    def doc(**trace):
        row = dict(id="item", trace=[dict(calculation_id="calc_" + "b" * 24, **trace)])
        return {"type": "mapping@4", "data": {"items": [row]}}

    before = doc()
    incomplete = doc(origin="derived")
    wrong = doc(origin="derived", fields=["conversion.quantity"])
    fixed = doc(origin="derived", fields=["quantity"])
    check_receipt_placement(before, incomplete)
    with pytest.raises(ValueError, match="conversion"):
        check_receipt_placement(incomplete, wrong)
    check_receipt_placement(wrong, dict(wrong, gaps=["still investigating"]))
    check_receipt_placement(wrong, fixed)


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
        dict(basis_field="flow_description"),
        dict(scope_field="process_description"),
        dict(fulfillment="separate"),
        dict(fulfillment="not_required"),
        dict(scope_quote="@flow_name"),
        dict(basis_quote="@reference_description"),
        dict(covered_by="x"),
    ]:
        assert not author.call("map_select", **choose(**invalid))["ok"]
    path = mapping_receipts.directory(author.project, "trial") / (PRIMARY + ".json")
    atomic_json(path, {**load_json(path), "process_description_truncated": True})
    assert not author.call("map_select", **choose())["ok"]
    assert ok(author, "read") == before
    choice = choose()
    del choice["basis_quote"]
    choice.update(scope_quote="final sorting")
    assert ok(author, "map_select", **choice)["status"] == "held"
    assert ok(author, "map_summary")["database_status"] == "unknown"
    assert "mapping_warnings" not in ok(author, "validate")
    assert not ok(author, "deliver")["receipt"]["accounting"]


def test_unresolved_scope_cannot_trigger_unnecessary_conversion(author):
    record(author)
    args = choose(receipt=ALT, basis_quote="@flow_name", fulfillment="unknown")
    del args["scope_quote"]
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
