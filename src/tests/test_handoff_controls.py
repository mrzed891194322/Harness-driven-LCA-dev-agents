"""Exercise authorised shared records and safe self-service under arbitrary role names."""

import pytest

from backend.lca.control import Control
from backend.lca.schema_fields import find_fields, preview
from tests.test_mapping_actions import ALT, ok
from tests.test_schema_fields import form

pytest_plugins = ["tests.test_mapping_actions"]


@pytest.fixture
def roles(editor, tmp_path):
    spec = editor.spec
    spec.update(
        project_id=editor.project.path.name,
        agents={
            "editor": dict(
                write=True,
                mapping_tools="compact",
                contacts=["sourcing"],
                shared_notes=["read", "write"],
                tools=["calculation.convert"],
            ),
            "sourcing": dict(
                write=False,
                mapping_tools="candidates",
                contacts=["editor", "restricted"],
                shared_notes=["read", "write"],
                tools=["directory.lookup"],
            ),
            "restricted": dict(write=False, contacts=["editor"]),
            "reviewer": dict(
                write=False, contacts=["editor"], review=True, shared_notes=["read"]
            ),
        },
    )
    for name in spec["agents"]:
        (tmp_path / name).mkdir(exist_ok=True)
    return {
        name: Control(editor.project, spec, name, tmp_path / name)
        for name in spec["agents"]
    }


def record(c):
    return ok(
        c,
        "map_record",
        id="load",
        flow="meter",
        reason="reading",
        observations=[dict(source="sheet", cell="Utility!C4", unit="MJ")],
    )


def test_read_permissions_query_does_not_authorise_or_guess(roles):
    s = roles["sourcing"]
    assert not s.call("map.select", id="guess")["ok"]
    ans = ok(s, "check_access", operation="map.select")
    assert (
        ans["contacts"] == ["editor"]
        and ans["resolved_as"] == "map_select"
        and not ans["allowed"]
    )
    assert ok(s, "check_access", operation="read(provider_receipt_id)")["allowed"]
    assert not s.call("read(provider_receipt_id)")["ok"]
    assert not s.call("read", provider_receipt_id="provider_" + "7" * 24)["ok"]
    invalid = ok(s, "check_access", operation="map_slect")
    assert (
        invalid["code"] == "unknown_operation"
        and not invalid["contacts"]
        and "map_select" in invalid["suggestions"]
    )
    assert ok(s, "check_access", operation="editor")["code"] == "contact_name"
    assert ok(roles["editor"], "check_access", operation="lookup")["contacts"] == [
        "sourcing"
    ]
    assert not s.call("deliver")["ok"] and not s.submission.exists()


def test_send_spills_only_to_readers_and_brings_valid_references(roles):
    s, e, r = roles["sourcing"], roles["editor"], roles["reviewer"]
    created = record(e)
    assert created["auto_read"]
    assert not e.call("deliver")["ok"]
    assert not e.call("edit", path="", fields={"gaps": ["unknown"]})["ok"]
    item = ok(
        s, "shared_write", name="unit-check.csv", text="candidate,unit\nreading,g"
    )
    note = item["note_id"]
    assert not r.call("shared_write", name="b", text="more")["ok"]
    assert not r.call("edit", changes=[])["ok"] and not r.call("run_python")["ok"]
    assert not roles["restricted"].call("shared_read", note_id=note)["ok"]
    assert not s.call("send", to="restricted", note_ids=[note], message="review notes")[
        "ok"
    ]
    message = "温度换算核查\n" * 1100 + "end"
    assert not s.call("send", to="restricted", message=message)["ok"]
    for args in [
        dict(item_ids=["wrong"]),
        dict(receipt_ids=["provider_" + "1" * 24]),
        dict(note_ids=["note_" + "1" * 24]),
    ]:
        assert not s.call("send", to="editor", message=message, **args)["ok"]
    assert ok(r, "shared_read")["total"] == 1
    out = ok(
        s,
        "send",
        to="editor",
        message=message,
        note_ids=[note],
        item_ids=["load"],
        receipt_ids=[ALT],
    )
    assert out["accepted"] and all(
        x in out["message"] for x in [note, ALT, "load", out["note_id"]]
    )
    assert ok(e, "shared_read", note_id=note)["text"].startswith("candidate")
    assert ok(r, "shared_read")["total"] == 2
    chunks = []
    offset = 0
    while offset is not None:
        page = ok(e, "shared_read", note_id=out["note_id"], offset=offset)
        chunks.append(page["text"])
        offset = page["next_offset"]
    assert "".join(chunks) == message
    assert not e.call("deliver")["ok"]
    assert ok(e, "read")["revision"] == created["revision"]
    assert ok(e, "map_summary")["ready"] == 0
    assert not ok(e, "deliver")["receipt"]["accounting"]


def test_auto_read_does_not_refresh_stale_writer_or_overwrite(roles):
    e, s = roles["editor"], roles["sourcing"]
    record(e)
    assert not e.call("map_record", id="load", reason="alter", replace=True)["ok"]
    assert ok(s, "map_candidates", id="load", receipt=ALT, reason="comparable")[
        "auto_read"
    ]
    assert "变更" in e.call("map_defer", id="load", reason="investigate")["error"]
    ok(e, "read")
    ok(e, "map_summary", gaps=["unclear"])
    another = Control(e.project, e.spec, "editor", e.turn)
    assert not another.call("map_summary", gaps=["changed"])["ok"]
    assert ok(another, "read")["data"]["gaps"] == ["unclear"]


def test_dynamic_preview_does_not_grant_access_or_edit(roles):
    schema = form("mode", "equipment")
    doc = {"equipment": []}
    for path in ["equipment", "equipment[*]", "/equipment/*", "$.equipment[]"]:
        info = preview(schema, doc, path, {"mode": "wash"})
        assert info["path"] == "/equipment/-" and "volume" in info["missing"]
    assert doc == {"equipment": []}
    matches = find_fields(schema, "volume")["matches"]
    assert matches[0]["conditional"] and matches[0]["path"] == "/equipment/-"
    assert find_fields(schema, "value")["matches"][0]["path"] == "/equipment/-/details"
    assert len(find_fields(schema, "value")["matches"]) == 2
    assert ok(roles["sourcing"], "inspect_schema", field="quantity")["schema"][
        "matches"
    ]
