"""Role-scoped edits use the active index, not a node name or an array offset."""

from copy import deepcopy

import pytest

from backend.lca.control import Control
from backend.lca.storage import Project
from tests.test_foreground_items import editor, item
from tests.test_mapping_actions import ok
from tests.test_model_compact import meter, output, select
from tests.test_model_node import task as task


@pytest.fixture
def writer(tmp_path):
    schema = {
        "x-lca-index": "/set~1a",
        "x-lca-id": "sku",
        "properties": {
            "phase": {"enum": ["draft", "checked"]},
            "notes": {"type": "array", "items": {"type": "string"}},
            "set/a": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "sku": {"type": "string"},
                        "count": {"type": "integer"},
                        "detail": {
                            "type": "object",
                            "properties": {"memo": {"type": "string"}},
                        },
                    },
                },
            },
        },
    }
    doc = {
        "phase": "draft",
        "notes": [],
        "set/a": [{"sku": "x", "count": 1}, {"sku": "a/b~", "count": 2}],
    }
    spec = dict(
        schema=schema,
        key="catalog",
        owner="turn",
        metadata={},
        inputs={},
        agents={"a": dict(grouped=True, controls=["read", "edit", "inspect_schema"])},
        delivery={"by": "a"},
    )
    project = Project(tmp_path, "trial")
    project.start("catalog", "turn", doc)
    return Control(project, spec, "a", tmp_path)


def test_lookup_does_not_grant_revision_or_guess_a_write_path(writer):
    c = writer

    def look(**args):
        return ok(c, "inspect_schema", **args)["schema"]

    assert look(path="phase")["matches"][0]["enum"] == ["draft", "checked"]
    assert look(path="notes")["matches"][0]["items"]["type"] == "string"
    assert look(path="catalog/set~1a", field="sku")["matches"][0]["path"] == "/set~1a/-"
    assert look(path="/set~1a/1/count")["matches"][0]["type"] == "integer"
    assert look(path="/set~1a/-/detail/memo")["matches"]
    assert not look(path="notes", field="count")["matches"]
    assert not c.call("inspect_schema", path="phase", values={"count": 5})["ok"]
    assert not c.call("edit", item_id="x", fields={"count": 5})["ok"]
    assert c.revision is None


def test_nonstandard_index_and_key_follow_ids_across_delete(writer):
    c = writer
    before = ok(c, "read")
    ok(c, "edit", fields={"phase": "checked"})
    ok(c, "edit", remove_id="x")
    ok(c, "edit", item_id="a/b~", fields={"count": 7})
    ok(c, "edit", item_id="a/b~", path="detail", fields={"memo": "audit"})
    saved = ok(c, "read")
    assert saved["data"] == {
        "phase": "checked",
        "notes": [],
        "set/a": [{"sku": "a/b~", "count": 7, "detail": {"memo": "audit"}}],
    }
    assert saved["revision"] == before["revision"] + 4


@pytest.mark.parametrize(
    "args",
    [
        {"remove_id": "absent"},
        {"item_id": "not-there", "fields": {"count": 5}},
        {"item_id": "x", "fields": {"sku": "y"}},
        {"path": "/set~1a/1", "fields": {"count": 5}},
        {"changes": [{"op": "remove", "path": "/set~1a/1", "value": {"sku": "x"}}]},
        {"changes": [{"op": "replace", "path": "/set~1a/0", "value": {"sku": "z"}}]},
        {"changes": [{"op": "add", "path": "/set~1a/-", "value": {"sku": "x"}}]},
        {"changes": [{"op": "replace", "path": "", "value": {"phase": "checked"}}]},
        {
            "changes": [
                {"op": "replace", "path": "/phase", "value": "checked"},
                {"op": "replace", "path": "/set~1a", "value": []},
            ]
        },
        {
            "changes": [
                {"op": "remove", "path": "/set~1a/0"},
                {"op": "add", "path": "/set~1a/0", "value": {"sku": "x"}},
            ]
        },
        {"item_id": "x", "remove_id": "a/b~"},
        {"item_id": "x", "path": "/set~1a/1", "fields": {"count": 9}},
    ],
)
def test_ambiguous_or_lossy_edits_have_no_side_effects(writer, args):
    before = ok(writer, "read")
    assert not writer.call("edit", **args)["ok"]
    assert ok(writer, "read") == before


def test_older_reader_cannot_delete_even_if_id_survives(writer, tmp_path):
    other = Control(writer.project, writer.spec, "a", tmp_path)
    ok(writer, "read")
    ok(other, "read")
    ok(writer, "edit", remove_id="x")
    assert not other.call("edit", remove_id="a/b~")["ok"]
    assert ok(other, "read", index=True)["item_ids"] == ["a/b~"]


def test_safeguard_original_observation_and_allow_real_zero(tmp_path):
    c = editor(tmp_path, b"probe\nA 0 kg\n")
    ok(c, "read")
    ok(c, "edit", path="", items=[item(value=0)])
    before = ok(c, "read")
    for args in [
        dict(fields={"id": "renamed"}),
        dict(item_id="a", path="trace[0]", fields={"ref": "new#L1"}),
        dict(item_id="a", path="trace[0].raw", fields={"value": 5}),
    ]:
        assert not c.call("edit", **args)["ok"]
    assert ok(c, "read") == before
    result = c.call("edit", path="data.items[]", items=[item()])
    assert not result["ok"] and "只传 items" in result["error"]
    assert ok(c, "read") == before
    ok(c, "edit", item_id="a", fields={"reason": "measured"})
    assert ok(c, "read")["data"]["data"]["items"][0]["quantity"] == 0


def test_batch_points_to_exact_entry_and_cannot_change_adopted_rows(task):
    c, db, rid, _ = task
    ok(c, "read")
    ok(c, "edit", process=output())
    row = meter()
    del row["reason"]
    before = ok(c, "read")
    result = c.call("map_record", rows=[meter(id="another", line=1, value=10), row])
    assert not result["ok"] and "rows[1].reason" in result["error"]
    assert ok(c, "read") == before
    ok(c, "map_record", **meter())
    ok(c, "map_select", id=row["id"], **select(rid))
    saved = ok(c, "read")
    wrong = dict(
        name="Different", observation=dict(source="S1", line=4, value=2, unit="kg")
    )
    assert not c.call("map_summary", reference_flow=wrong)["ok"]
    for args in [
        dict(item_id=row["id"], fields={"reason": "other"}),
        dict(remove_id=row["id"]),
    ]:
        assert not c.call("edit", **args)["ok"]
    doc = deepcopy(saved["data"])
    doc["data"]["items"][0]["reason"] = "other"
    assert not c.call("edit", changes=[dict(op="replace", path="", value=doc)])["ok"]
    assert ok(c, "read") == saved and not db.writes
    ok(c, "map_summary")
    assert ok(c, "build_model")["exchanges"] == 1


def test_whole_document_cannot_bypass_row_identity_but_named_patch_can_fix_a_field(
    writer,
):
    before = ok(writer, "read")
    changed = deepcopy(before["data"])
    changed["set/a"][1]["count"] = 13
    assert not writer.call(
        "edit", changes=[dict(op="replace", path="", value=changed)]
    )["ok"]
    assert not writer.call(
        "edit", item_id="x", changes=[dict(op="replace", path="1/count", value=13)]
    )["ok"]
    assert ok(writer, "read") == before
    ok(
        writer,
        "edit",
        item_id="a/b~",
        changes=[dict(op="replace", path="/count", value=13)],
    )
    assert ok(writer, "read")["data"] == changed


def test_unverified_placeholder_is_not_a_raw_quantity(tmp_path):
    from backend.lca.cell_evidence import check_cells

    c = editor(tmp_path, b"No reading\n0 kg\n")
    ok(c, "read")
    ok(c, "edit", items=[item(ref="S1#L2", value=0)])
    doc = ok(c, "read")["data"]
    row = doc["data"]["items"][0]
    row.update(state="unknown", quantity=None, reason="another period")

    def check():
        return check_cells(c.project, doc, c.spec["metadata"])

    assert not check()
    trace = row["trace"][0]
    for ref in ["s-actual#summary", "s-actual#L1", "s-actual#Sheet!A1"]:
        trace["ref"] = ref
        assert check()
    trace.update(origin="unsupported", reason="no reading")
    trace.pop("raw")
    trace.pop("ref")
    assert not check()


def test_absent_index_is_explicitly_a_template(writer):
    info = ok(writer, "inspect_schema", path="/set~1a/99")["schema"]
    assert "定义" in info["hint"] and info["matches"][0]["type"] == "array"
    assert writer.revision is None


def test_removal_of_auxiliary_row_must_confirm_id(task):
    c = task[0]
    ok(c, "read")
    ok(c, "edit", process=output(final=False))
    original = ok(c, "read")
    remove = dict(op="remove", path="/processes/0")
    for bad in [remove, dict(remove, value={"id": "other"})]:
        assert not c.call("edit", changes=[bad])["ok"]
        assert ok(c, "read") == original
    ok(c, "edit", changes=[dict(remove, value={"id": "finish"})])
    assert not ok(c, "read")["data"]["processes"]


def test_validation_hints_follow_unique_identifiers(writer):
    from backend.lca.schema_fields import repair_hint

    doc = ok(writer, "read")["data"]
    issue = {"path": "/set~1a/1/count"}
    schema = writer.spec["schema"]
    tip = repair_hint(schema, doc, issue)
    assert tip["item_id"] == "a/b~" and "count" in tip["tips"]
    doc["set/a"][0]["sku"] = "a/b~"
    assert not repair_hint(schema, doc, issue)


def _with_inspect(ctrl, tmp_path, actor):
    spec = deepcopy(ctrl.spec)
    role = spec["agents"][actor]
    grants = list(role.get("controls") or [])
    if "inspect_schema" not in grants:
        grants.append("inspect_schema")
        role["controls"] = grants
    return Control(ctrl.project, spec, actor, tmp_path / f"{actor}-inspect")


def test_inspect_edit_shortcuts_defs_and_trailing_slash(tmp_path, task):
    from tests.test_factor_edit import editor as factor_editor

    impact = _with_inspect(factor_editor(tmp_path / "impact"), tmp_path / "impact", "writer")
    for args in (
        dict(path="factor_analysis"),
        dict(field="factor_analysis"),
    ):
        info = ok(impact, "inspect_schema", **args)["schema"]
        blob = str(info)
        assert "factor_analysis" in blob
        assert "schema.edit" in blob or "edit(" in blob
    model = task[0]
    transfer = ok(model, "inspect_schema", path="transfer")["schema"]
    assert "transfer" in str(transfer)
    assert "schema.edit" in str(transfer) or "edit(" in str(transfer)
    fg = editor(tmp_path / "fg")
    inspected = _with_inspect(fg, tmp_path / "fg", "editor")
    assert ok(inspected, "inspect_schema", path="context/")["ok"]
    row = ok(inspected, "inspect_schema", path="/$defs/row")["schema"]
    assert "此处未找到该字段" not in str(row)
    adoption = ok(model, "inspect_schema", path="#/$defs/adoption")["schema"]
    assert "此处未找到该字段" not in str(adoption)


def test_item_id_can_update_nested_calculation_object_while_top_array_stays_protected(
    tmp_path,
):
    from tests.test_factor_edit import editor as factor_editor
    from tests.test_factor_edit import example, write

    ctrl = factor_editor(tmp_path / "impact")
    doc = write(ctrl, example())
    row = doc["contributions"][0]
    calc = deepcopy(row["share_calculation"])
    calc["inputs"] = list(calc["inputs"])
    ok(
        ctrl,
        "edit",
        item_id=row["id"],
        fields={"share_calculation": calc},
    )
    before = ok(ctrl, "read")
    blocked = ctrl.call("edit", fields={"contributions": doc["contributions"]})
    assert not blocked["ok"]
    assert ok(ctrl, "read") == before
    fg = editor(tmp_path / "fg")
    ok(fg, "read")
    ok(fg, "edit", items=[item()])
    saved = ok(fg, "read")
    tamper = fg.call( "edit", item_id="a", path="trace[0].raw", fields={"value": 9})
    assert not tamper["ok"]
    assert ok(fg, "read") == saved
