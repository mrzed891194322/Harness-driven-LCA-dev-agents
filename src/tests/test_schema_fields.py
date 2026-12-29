"""A custom schema can change vocabulary and shape without changing the field editor."""

from copy import deepcopy
from pathlib import Path

import jsonpatch
import pytest

from backend.lca.control import Control
from backend.lca.definitions import load_schema
from backend.lca.schema_fields import changes, describe
from backend.lca.storage import Project

ROOT = Path(__file__).resolve().parents[2]


def form(tag="phase", group="panels"):
    return {
        "type": "object",
        "properties": {
            group: {"type": "array", "items": {"$ref": "#/$defs/panel"}},
            "sealed": {
                "type": "object",
                "readOnly": True,
                "properties": {"value": {"type": "number"}},
            },
        },
        "$defs": {
            "reading": {"type": "number", "minimum": 0},
            "panel": {
                "type": "object",
                "required": [tag],
                "properties": {
                    tag: {"enum": ["drain", "wash"], "description": "production step"},
                    "sensor/code~1": {"type": "string"},
                    "stamp": {"type": "string", "readOnly": True},
                    "details": {
                        "type": "object",
                        "properties": {
                            "value": {"$ref": "#/$defs/reading"},
                            "serial": {"readOnly": True},
                            "note": {"type": "string"},
                        },
                    },
                },
                "allOf": [
                    {
                        "if": {
                            "required": [tag],
                            "properties": {tag: {"const": "wash"}},
                        },
                        "then": {
                            "required": ["volume"],
                            "properties": {
                                "volume": {
                                    "$ref": "#/$defs/reading",
                                    "description": "Recorded volume",
                                }
                            },
                        },
                        "else": {
                            "required": ["ticket"],
                            "properties": {"ticket": {"type": "integer"}},
                        },
                    },
                    {
                        "if": {"properties": {tag: {"const": "drain"}}},
                        "then": {"properties": {"sensor/code~1": {"readOnly": True}}},
                    },
                ],
            },
        },
    }


@pytest.mark.parametrize("tag,group", [("phase", "panels"), ("kind", "records")])
def test_preview_and_append_do_not_assume_business_field_names(tag, group):
    schema = form(tag, group)
    d = {group: []}
    path = f"/{group}/-"
    info = describe(schema, d, path, {tag: "wash"})
    assert d == {group: []}
    assert info["missing"] == ["volume"]
    assert info["fields"]["volume"]["description"] == "Recorded volume"
    assert info["fields"]["volume"]["type"] == "number"
    assert info["fields"][tag]["enum"] == ["drain", "wash"]
    assert info["fields"]["stamp"]["readOnly"]
    assert "ticket" not in info["fields"]
    new = jsonpatch.apply_patch(d, changes(schema, d, path, {tag: "wash"}))
    loc = f"/{group}/0"
    assert describe(schema, new, loc)["missing"] == ["volume"]
    result = jsonpatch.apply_patch(new, changes(schema, new, loc, {"volume": 0}))
    assert describe(schema, result, loc)["missing"] == []
    assert describe(schema, result, loc, {tag: "drain"})["missing"] == ["ticket"]
    assert new[group][0] == {tag: "wash"}


def test_escape_names_missing_children_and_object_patch_preserves_unspecified_values():
    schema = form()
    d = {
        "panels": [
            {"phase": "wash", "details": {"serial": "kept", "value": 4}},
            {"phase": "wash"},
        ]
    }
    args = {"sensor/code~1": "S1", "details": {"note": "confirmed"}}
    ops = changes(schema, d, "/panels/0", args)
    assert ops[0]["path"] == "/panels/0/sensor~1code~01"
    updated = jsonpatch.apply_patch(d, ops)
    assert updated["panels"][0]["details"] == {
        "serial": "kept",
        "value": 4,
        "note": "confirmed",
    }
    assert jsonpatch.apply_patch(
        d, changes(schema, d, "/panels/1/details", {"value": 15})
    )["panels"][1]["details"] == {"value": 15}


@pytest.mark.parametrize(
    "at,fields",
    [
        ("/panels/0", {"unknown": True}),
        ("/panels/0", {"phase": "other"}),
        ("/panels/0", {"volume": -1}),
        ("/panels/0", {"volume": "3"}),
        ("/panels/0", {"ticket": 3}),
        ("/panels/0", {"stamp": "new"}),
        ("/panels/0", {"phase": "drain", "sensor/code~1": "new"}),
        ("/panels/0", {"details": {"serial": "change"}}),
        ("/panels/0/details", {"serial": "change"}),
        ("/panels/0/details", {"value": False}),
        ("/sealed", {"value": 9}),
        ("", {"sealed": {"value": 9}}),
        ("", {"panels": []}),
        ("/panels/1", {"phase": "wash"}),
        ("/panels/01", {"phase": "wash"}),
        ("/panels/-/details", {"value": 33}),
        ("not a pointer", {"k": "unknown"}),
        ("/invisible", {"hack": True}),
        ("/panels/0", {}),
    ],
)
def test_unsafe_invalid_and_undeclared_fields_are_rejected(at, fields):
    d = {
        "panels": [{"phase": "wash", "stamp": "fixed", "details": {"serial": "abc"}}],
        "sealed": {"value": 5},
    }
    before = deepcopy(d)
    with pytest.raises(ValueError):
        changes(form(), d, at, fields)
    assert before == d


def test_switching_condition_cannot_unlock_a_protected_field_in_same_edit():
    d = {"panels": [{"phase": "drain", "sensor/code~1": "locked"}]}
    with pytest.raises(ValueError, match="只读"):
        changes(form(), d, "/panels/0", {"phase": "wash", "sensor/code~1": "new"})


@pytest.mark.parametrize(
    "ref", ["#/$defs/panel", "#/$defs/missing", "https://example.invalid/blocked", "#"]
)
def test_no_remote_or_recursive_expansion(ref):
    s = form()
    s["$defs"]["panel"]["properties"]["more"] = {"$ref": ref}
    with pytest.raises(ValueError):
        describe(s, {"panels": []}, "/panels/-")


def test_original_target_schemas_use_their_own_conditions():
    for name in ("foreground", "mapping"):
        schema = load_schema(ROOT / "harness" / "schemas" / f"{name}.json")
        doc = {"data": {"items": []}}
        preview = describe(schema, doc, "/data/items/-", {"state": "matched"})
        assert "id" in preview["missing"]
        assert ("selected" in preview["missing"]) == (name == "mapping")
        if name == "mapping":
            assert describe(schema, doc, "/data/items/-", {"state": "pending"})[
                "fields"
            ]["selected"]["forbidden"]
            with pytest.raises(ValueError):
                changes(
                    schema,
                    doc,
                    "/data/items/-",
                    {"state": "pending", "selected": "outside"},
                )


def test_control_keeps_role_and_revision_boundaries(tmp_path):
    p = Project(tmp_path, "custom")
    p.start("template", "turn", {"panels": []})
    spec = dict(
        schema=form(),
        key="template",
        owner="turn",
        metadata={},
        inputs={},
        agents={"one": {"write": ["template"]}, "reader": {}},
        delivery={"by": "one"},
    )
    author = Control(p, spec, "one", tmp_path)
    reader = Control(p, spec, "reader", tmp_path)
    preview = reader.call("inspect_schema", path="/panels/-", values={"phase": "wash"})
    assert not preview["schema"]["writable"] and preview["schema"]["missing"] == [
        "volume"
    ]
    assert not reader.call("edit", path="/panels/-", fields={"phase": "wash"})["ok"]
    assert not author.call("edit", path="/panels/-", fields={"phase": "wash"})["ok"]
    author.call("read")
    assert author.call("edit", path="/panels/-", fields={"phase": "wash"})["ok"]
    assert not author.call("validate")["valid"]
    assert author.call("edit", path="/panels/0", fields={"volume": 17})["ok"]
    assert author.call("validate")["valid"]


def test_cannot_drop_read_only_array_items_by_supplying_empty_list():
    schema = {
        "properties": {
            "codes": {"type": "array", "items": {"type": "string", "readOnly": True}}
        }
    }
    with pytest.raises(ValueError, match="只读"):
        changes(schema, {"codes": ["permanent"]}, "", {"codes": []})
