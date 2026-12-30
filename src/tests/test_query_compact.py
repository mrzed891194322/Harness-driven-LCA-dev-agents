"""Offline query checks through the same MCP schema and dispatch as Pi."""

import asyncio
import json
from unittest.mock import Mock

import olca_schema as o
import pytest

from harness.tools.control_openlca import main
from harness.tools.shared.control_openlca import readonly


@pytest.fixture
def client(monkeypatch, tmp_path):
    fake = Mock(spec_set=["get_descriptors", "close"])
    monkeypatch.setenv("LCA_IPC_LOCK_ROOT", str(tmp_path / "locks"))
    monkeypatch.setenv("OPENLCA_IPC_PORT", "1")
    monkeypatch.setattr(readonly, "create_ipc_client", lambda *_: fake)
    return fake


def query(entity_type="Process", **args):
    reply = asyncio.run(
        main.mcp.call_tool("query_descriptors", {"entity_type": entity_type, **args})
    )
    assert not reply.is_error
    return reply.structured_content


def test_visible_schema_and_invalid_target_feedback(client):
    tool = next(
        t for t in asyncio.run(main.mcp.list_tools()) if t.name == "query_descriptors"
    )
    assert tool.annotations.read_only_hint
    props = tool.input_schema["properties"]
    assert tool.input_schema["required"] == ["entity_type"]
    assert props["location"]["default"] == ""
    assert props["limit"]["default"] == 6 and props["limit"]["maximum"] == 200
    assert props["offset"]["minimum"] == 0
    bad = query(target_category="country")
    assert bad["ok"] is False and "location" in bad["error"]
    client.get_descriptors.assert_not_called()


def test_exact_location_before_pagination_and_no_automatic_choice(client):
    rows = [
        o.Ref(id=f"p{i}", name="water treatment", location=loc)
        for i, loc in enumerate(["X-AA", None, "AAB", "AA", "aa"])
    ]
    client.get_descriptors.return_value = [
        *rows,
        o.Ref(id="o", name="steel", location="AA"),
    ]
    args = dict(search=" WATER ", location=" aa ", limit=1)
    first = query(**args)
    second = query(**args, offset=first["next_offset"])
    assert first["total_descriptors"] == 6 and first["name_matches"] == 5
    assert first["total_matches"] == 2 and first["items"][0]["id"] == "p3"
    assert first["items"][0]["location"] == "AA"
    assert second["items"][0]["id"] == "p4" and second["next_offset"] is None
    absent = query(search="water", location="ZZ")
    assert absent["items"] == [] and absent["name_matches"] == 5
    assert "location" in absent["hint"] and not absent["has_more"]
    assert query(search="water")["returned"] == 5


def test_long_flow_pages_preserve_identity_and_cursor(client):
    rows = [
        o.Ref(
            id=f"00000000-0000-0000-0000-{i:012d}",
            name=f"clean water supply {i}",
            category="water/" + "distribution/" * 10,
            description="工艺 " * 2000,
            ref_unit="m3",
        )
        for i in range(50)
    ]
    client.get_descriptors.return_value = rows
    seen = []
    offset = 0
    while offset is not None:
        page = query("Flow", search="water", limit=200, offset=offset)
        assert len(json.dumps(page, ensure_ascii=False, indent=2).encode()) < 6000
        assert page["total_matches"] == len(rows) and 0 < page["returned"] < 10
        for item in page["items"]:
            assert item["description_truncated"] and item["ref_unit"] == "m3"
            assert item["category"] == rows[0].category and item["outside_project"]
            seen.append(item["id"])
        assert page["next_offset"] == (len(seen) if page["has_more"] else None)
        offset = page["next_offset"]
    assert seen == [r.id for r in rows]
    # Existing Python consumers still get full descriptors and the old page size.
    direct = readonly.query_descriptors("localhost", 1, "Flow")
    assert direct["returned"] == 50
    assert direct["items"][0]["description"] == rows[0].description
    client.get_descriptors.assert_called_with(o.Flow)
