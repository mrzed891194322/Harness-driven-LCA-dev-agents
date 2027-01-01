"""Fail-closed import guard and category re-check in cleanup delete."""

from __future__ import annotations

from types import SimpleNamespace

import olca_schema

from harness.tools.shared.control_openlca.cleanup import delete_entities
from harness.tools.shared.control_openlca.importer import (
    _outside_project_import_refusal,
)

PROJECT = "202606-harness-agent-LCA"


class _Client:
    def __init__(self, store=None, raise_on_get=False):
        self.store = store or {}
        self.raise_on_get = raise_on_get
        self.deleted: list[str] = []

    def get(self, model_type, entity_id):
        # import guard (not cleanup) still uses a full get
        return self.get_descriptor(model_type, entity_id)

    def get_descriptor(self, model_type, entity_id):
        if self.raise_on_get:
            raise RuntimeError("ipc down")
        return self.store.get(entity_id)

    def delete(self, ref):
        self.deleted.append(ref.id)


def _desc(entity_id, name="x"):
    return SimpleNamespace(
        id=entity_id, name=name, to_ref=lambda: SimpleNamespace(id=entity_id)
    )


def test_import_guard_refuses_when_get_raises():
    item = {"entity_type": "Flow", "id": "f1"}
    refusal = _outside_project_import_refusal(_Client(raise_on_get=True), item, PROJECT)
    assert refusal is not None and "拒绝写入" in refusal


def test_import_guard_allows_not_found():
    item = {"entity_type": "Flow", "id": "f1"}
    assert _outside_project_import_refusal(_Client(), item, PROJECT) is None


def test_no_legacy_deletion_even_inside_category():
    store = {
        "own": SimpleNamespace(id="own", category=f"{PROJECT}/flows"),
        "foreign": SimpleNamespace(id="foreign", category="Elementary flows/air"),
        "unit": SimpleNamespace(id="unit", category="Technical unit groups"),
    }
    client = _Client(store)
    entities = [
        (olca_schema.Flow, _desc("own")),
        (olca_schema.Flow, _desc("foreign")),
        (olca_schema.Flow, _desc("missing")),
        (olca_schema.UnitGroup, _desc("unit")),
    ]
    count, errors = delete_entities(
        client,
        entities,
        [olca_schema.Flow, olca_schema.UnitGroup],
        project_name=PROJECT,
    )
    assert client.deleted == [] and count == 0 and errors


def test_delete_skips_when_lookup_errors():
    client = _Client(raise_on_get=True)
    count, errors = delete_entities(
        client,
        [(olca_schema.Flow, _desc("own"))],
        [olca_schema.Flow],
        project_name=PROJECT,
    )
    assert count == 0 and client.deleted == [] and errors


def test_legacy_confirmation_blocked_before_connection(monkeypatch):
    from harness.tools.shared.control_openlca import cleanup, cleanup_service

    def forbidden(*args, **kwargs):
        raise AssertionError("must not connect")

    monkeypatch.setattr(cleanup, "connect_ipc", forbidden)
    monkeypatch.setattr(cleanup_service, "health_check", forbidden)
    for cat in ("", PROJECT, "background"):
        result = cleanup.run_cleanup_output("offline", 1, cat, confirm=True)
        assert not result["ok"] and result["deleted_count"] == 0
    ok, _, data = cleanup_service.run_openlca_clean(dry_run=False)
    assert not ok and data["deleted_count"] == 0


def test_low_level_rpc_blocks_unsafe_mutations():
    import pytest

    from harness.tools.shared.control_openlca.connection import BoundedIPCClient

    client = object.__new__(BoundedIPCClient)
    for method in ("data/create/system", "data/delete", "data/put"):
        with pytest.raises(PermissionError):
            client.rpc_call(method, {})
    with pytest.raises(ValueError):
        client.rpc_call("data/put", {"category": "background"})


def test_create_categorized_product_system_guards_category(monkeypatch):
    import olca_ipc
    import pytest

    from harness.tools.shared.control_openlca.connection import BoundedIPCClient

    client = object.__new__(BoundedIPCClient)
    client.url = "http://offline:1"
    bad_root = olca_schema.Process(id="p-bg", name="BG", category="ecoinvent")
    cfg = olca_schema.LinkingConfig(prefer_unit_processes=True)
    with pytest.raises(PermissionError):
        client.create_categorized_product_system(bad_root, cfg, PROJECT)

    good_root = olca_schema.Process(id="p-fg", name="FG", category=PROJECT)
    saved = {"ps-new": {"@type": "ProductSystem", "@id": "ps-new", "name": "FG", "refProcess": {"@id": "p-fg"}, "category": None}}
    calls = []

    def fake_rpc(self, method, params=None):
        calls.append(method)
        if method == "data/create/system":
            return {"@type": "ProductSystem", "@id": "ps-new"}, None
        if method == "data/get" and params["@type"] == "Process":
            return good_root.to_dict(), None
        if method == "data/get" and params["@type"] == "ProductSystem":
            return dict(saved["ps-new"]), None
        if method == "data/put":
            saved[params["@id"]] = dict(params)
            return {"@id": params["@id"]}, None
        raise AssertionError(method)

    monkeypatch.setattr(olca_ipc.Client, "rpc_call", fake_rpc)
    monkeypatch.setattr(
        client,
        "get_descriptor",
        lambda t, uid: SimpleNamespace(id=uid, category=saved[uid]["category"]),
    )
    sid = client.create_categorized_product_system(good_root, cfg, PROJECT)
    assert sid == "ps-new"
    assert saved["ps-new"]["category"] == PROJECT
    assert calls == ["data/get", "data/create/system", "data/get", "data/put"]
