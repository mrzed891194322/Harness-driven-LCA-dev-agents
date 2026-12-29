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


def test_grants_do_not_expose_an_operation_or_contact_directory(roles):
    for c in roles.values():
        assert "check_access" not in c.tools
        assert set(c.tools["send"]["inputSchema"]["properties"]) == {"to", "message"}
    s = roles["sourcing"]
    for name in ("deliver", "map.select", "map_slect", "editor", "check_access"):
        assert s.call(name) == {
            "ok": False,
            "code": "permission_denied",
            "error": "当前角色无权限。",
        }
    assert s.call("send", to="reviewer", message="please review") == s.denied()
    assert not s.submission.exists()


def test_send_requires_explicit_temp_file_for_long_text(roles):
    s, e, r = roles["sourcing"], roles["editor"], roles["reviewer"]
    created = record(e)
    assert created["auto_read"]
    assert not e.call("deliver")["ok"]
    assert not e.call("edit", path="", fields={"gaps": ["unknown"]})["ok"]
    message = "核" * 4001
    for target in ("editor", "restricted"):
        assert s.call("send", to=target, message=message) == {
            "ok": False,
            "error": "消息超过 4000 字符，请将正文写入临时文件，send 只发文件编号。",
        }
    for key in ("item_ids", "receipt_ids", "note_ids"):
        assert not s.call("send", to="editor", message="text", **{key: ["id"]})["ok"]
    assert not s.submission.exists()
    assert ok(r, "shared_read")["total"] == 0
    assert message not in s.rejections.read_text()
    assert not r.call("shared_write", name="b", text="more")["ok"]
    assert not r.call("edit", changes=[])["ok"] and not r.call("run_python")["ok"]
    note = ok(s, "shared_write", name="comparison.txt", text=message)["note_id"]
    assert not roles["restricted"].call("shared_read", note_id=note)["ok"]
    assert ok(s, "send", to="editor", message=note) == {"ok": True, "accepted": True}
    assert ok(e, "shared_read", note_id=note)["text"] == message
    assert ok(r, "shared_read")["total"] == 1
    assert not e.call("deliver")["ok"]
    assert ok(e, "read")["revision"] == created["revision"]
    assert ok(e, "map_summary")["ready"] == 0
    assert not ok(e, "deliver")["receipt"]["accounting"]


def test_send_accepts_4000_characters_without_file_or_echo(roles):
    s = roles["sourcing"]
    text = "核😀" * 2000
    assert ok(s, "send", to="editor", message=text) == {"ok": True, "accepted": True}
    assert ok(roles["editor"], "shared_read")["total"] == 0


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


@pytest.mark.parametrize(
    "accessible,review", [(True, True), (False, True), (True, False)]
)
def test_optional_review_guidance_never_grants_actions(tmp_path, accessible, review):
    from backend.lca.definitions import Node
    from backend.lca.planning import Plan, _assignment

    node = Node.model_validate(
        dict(
            id="study",
            title="Study",
            common_prompt="有合适的联系人时可送审，直至无新异议。",
            output="study",
            entry="author",
            delivery={"by": "author"},
            agents={
                "author": dict(
                    task="Draft",
                    write=["study"],
                    contacts=["checker"] if accessible else [],
                    model="local",
                ),
                "checker": dict(task="Check", review=review, model="local"),
            },
        )
    )
    roles = _assignment(tmp_path, node, Plan(workflow="study"))["agents"]
    author = roles["author"]
    assert ("send" in author["actions"]) == accessible
    assert ("review" in roles["checker"]["actions"]) == review
    assert "deliver" in author["actions"]
    assert all(r["prompt"].count("直至无新异议") == 1 for r in roles.values())
