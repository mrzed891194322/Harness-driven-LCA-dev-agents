"""import_lci never clears the target category; preflight lists retained entities read-only."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import olca_schema

from harness.tools.shared.control_openlca import importer as imp
from harness.tools.shared.control_openlca.lci_inventory import stable_hash

CAT = "202606-harness-agent-LCA"
LFP_FLOW = "00000000-0000-0000-0000-0000000000aa"


class _Desc:
    def __init__(self, entity_id: str, name: str, category: str) -> None:
        self.id = entity_id
        self.name = name
        self.category = category

    def to_ref(self):
        return SimpleNamespace(id=self.id)


class _Client:
    """In-memory openLCA stand-in: records deletes and puts, never touches IPC."""

    def __init__(self) -> None:
        self.deleted: list[str] = []
        self.saved = {}
        self.puts: list[str] = []
        self.descriptors = {
            olca_schema.Flow: [
                _Desc("sal-f1", "salbutamol flow", CAT),
                _Desc("bg-1", "background flow", "ecoinvent"),
            ],
            olca_schema.Process: [_Desc("sal-p1", "salbutamol process", f"{CAT}/sub")],
            olca_schema.ProductSystem: [_Desc("sal-ps", "salbutamol ps", CAT)],
        }

    def get_descriptors(self, model_type):
        return list(self.descriptors.get(model_type, []))

    def get(self, model_type, entity_id):
        return self.saved.get(entity_id)

    def put(self, entity):
        assert entity.category == CAT
        self.saved[entity.id] = entity
        self.puts.append(entity.id)
        return SimpleNamespace(id=entity.id)

    def delete(self, ref):
        self.deleted.append(ref.id)


def _lci(tmp_path: Path) -> Path:
    root = tmp_path / "LCI"
    (root / "flows").mkdir(parents=True)
    flow = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Flow",
        "@id": LFP_FLOW,
        "name": "LFP flow",
        "category": CAT,
        "flowType": "PRODUCT_FLOW",
    }
    (root / "flows" / "flow.json").write_text(json.dumps(flow), encoding="utf-8")
    return root


def test_preflight_lists_other_project_entities_as_retained(tmp_path):
    result, _, _ = imp._inspect_import("127.0.0.1", 1, _lci(tmp_path), CAT, _Client())
    assert result["ok"] is True, result["errors"]
    assert result["overwrite_delete_scope"] == []
    retained = result["retained_project_entities"]
    assert [e["id"] for e in retained] == ["sal-f1", "sal-p1", "sal-ps"]
    assert {e["action"] for e in retained} == {"retain"}
    assert result["counts"] == {
        "planned": 1,
        "overwrite_or_delete": 0,
        "retained_project_entities": 3,
    }


def test_preflight_hash_still_covers_full_target_category(tmp_path):
    result, _, targets = imp._inspect_import(
        "127.0.0.1", 1, _lci(tmp_path), CAT, _Client()
    )
    legacy_scope = sorted(
        ({**imp._descriptor_record(t, d), "action": "delete"} for t, d in targets),
        key=lambda item: (item["entity_type"], str(item["id"] or "")),
    )
    assert len(legacy_scope) == 3
    assert result["target_scope_fingerprint"] == stable_hash(legacy_scope)


def test_fresh_import_does_not_delete_other_project_entities(tmp_path):
    _, inventory, targets = imp._inspect_import(
        "127.0.0.1", 1, _lci(tmp_path), CAT, _Client()
    )
    client = _Client()
    _, imported, failed, deleted, errors = imp._execute_import(
        client, inventory, targets, CAT
    )
    assert client.deleted == []
    assert client.puts == [LFP_FLOW]
    assert (imported, failed, deleted, errors) == (1, 0, 0, [])


def test_resume_import_does_not_delete_other_project_entities(tmp_path):
    _, inventory, targets = imp._inspect_import(
        "127.0.0.1", 1, _lci(tmp_path), CAT, _Client()
    )
    client = _Client()
    imp._execute_import(client, inventory, targets, CAT, resume=True)
    assert client.deleted == []
    assert client.puts == [LFP_FLOW]


def test_preflight_and_import_reject_existing_id_in_any_category(tmp_path):
    root = _lci(tmp_path)
    for category in (CAT, CAT + "/sub", "background", None):
        client = _Client()
        existing = _Desc(LFP_FLOW, "prior", category)
        client.descriptors[olca_schema.Flow].append(existing)
        client.saved[LFP_FLOW] = existing
        result, inventory, targets = imp._inspect_import(
            "offline", 1, root, CAT, client
        )
        assert not result["ok"] and result["errors"]
        _, imported, failed, deleted, errors = imp._execute_import(
            client, inventory, targets, CAT
        )
        assert errors and failed == 1 and imported == deleted == 0
        assert not client.puts and not client.deleted
