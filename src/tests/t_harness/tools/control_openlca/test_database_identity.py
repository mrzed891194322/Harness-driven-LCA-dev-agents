"""Offline database identity resolution for import preflight (no IPC)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.tools.shared.control_openlca import category, importer
from harness.tools.shared.control_openlca import operations as ops

DB = "ecoinvent 3.11 Cutoff System-Processes 2025-01-31"
CAT = "202606-harness-agent-LCA"
TRIAL = CAT + "/trial"
REPO = Path(__file__).resolve().parents[5]


@pytest.fixture(autouse=True)
def _clear_config_cache():
    category.configured_database_name.cache_clear()
    yield
    category.configured_database_name.cache_clear()


class _FakeDatabase:
    """In-memory openLCA client: get_descriptors only, no sockets or writes."""

    def __init__(self):
        self.get_descriptor_calls: list[object] = []
        self.get_calls: list[tuple] = []

    def get_descriptors(self, model_type):
        self.get_descriptor_calls.append(model_type)
        return []

    def get(self, model_type, key):
        self.get_calls.append((model_type, key))
        return None

    def put(self, obj):
        raise AssertionError("test must not write to the database")

    def delete(self, ref):
        raise AssertionError("test must not write to the database")


def _write_flow_lci(root: Path) -> Path:
    lci = root / "lci"
    (lci / "flows").mkdir(parents=True)
    (lci / "flows" / "new.json").write_text(
        json.dumps(
            {
                "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
                "@type": "Flow",
                "@id": "00000000-0000-0000-0000-0000000000aa",
                "name": "new",
                "category": CAT,
            }
        ),
        encoding="utf-8",
    )
    return lci


def test_active_database_label_priority(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[openlca]\ndatabase_name = {json.dumps(DB)}\n", encoding="utf-8")
    monkeypatch.setattr(category, "_CONFIG_FILE", cfg)
    category.configured_database_name.cache_clear()

    assert importer._active_database_label("http://x", "from-arg") == ("from-arg", "argument")

    monkeypatch.delenv("OPENLCA_DATABASE_NAME", raising=False)
    assert importer._active_database_label("http://x", None) == (DB, "config.toml")

    monkeypatch.setenv("OPENLCA_DATABASE_NAME", "env-db")
    assert importer._active_database_label("http://x", None) == ("env-db", "OPENLCA_DATABASE_NAME")


def test_preflight_fails_without_identity(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENLCA_DATABASE_NAME", raising=False)
    cfg = tmp_path / "config.toml"
    cfg.write_text("[openlca]\n", encoding="utf-8")
    monkeypatch.setattr(category, "_CONFIG_FILE", cfg)
    category.configured_database_name.cache_clear()

    lci = tmp_path / "lci"
    lci.mkdir()
    (lci / "process.json").write_text(
        json.dumps(
            {
                "@id": "00000000-0000-0000-0000-000000000001",
                "@type": "Process",
                "name": "p",
            }
        ),
        encoding="utf-8",
    )
    client = _FakeDatabase()
    result, _, _ = importer._inspect_import(
        "127.0.0.1",
        1,
        lci,
        TRIAL,
        None,
        client=client,
    )
    assert result["ok"] is False
    assert result["database_identity_source"] == "missing"
    assert any("database_name" in err for err in result["errors"])
    assert client.get_descriptor_calls == []


def test_inspect_import_with_configured_name_reaches_snapshot(tmp_path, monkeypatch):
    """Configured identity must pass the early return and call the fake IPC snapshot."""
    monkeypatch.delenv("OPENLCA_DATABASE_NAME", raising=False)
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[openlca]\ndatabase_name = {json.dumps(DB)}\n", encoding="utf-8")
    monkeypatch.setattr(category, "_CONFIG_FILE", cfg)
    category.configured_database_name.cache_clear()

    lci = _write_flow_lci(tmp_path)
    client = _FakeDatabase()
    result, _, _ = importer._inspect_import(
        "offline",
        1,
        lci,
        TRIAL,
        None,
        client=client,
    )
    assert client.get_descriptor_calls, "must enter _database_snapshot (fake IPC), not return early"
    assert result["database_identity_source"] == "config.toml"
    assert result["active_database"] == DB
    assert result["status"] != "invalid_lci"
    assert result["ok"] is True
    assert result["status"] == "ready"
    assert result["planned_entities"]
    assert any(item["id"] == "00000000-0000-0000-0000-0000000000aa" for item in result["planned_entities"])


def test_import_rejects_database_name_mismatch_after_real_inspect(tmp_path, monkeypatch):
    """ops.preflight/import_request go through real _inspect_import; wrong identity is rejected."""
    monkeypatch.delenv("OPENLCA_DATABASE_NAME", raising=False)
    lci = _write_flow_lci(tmp_path)
    client = _FakeDatabase()
    args = dict(
        host="offline",
        port=1,
        lci_dir=lci,
        target_category=TRIAL,
        database_name=DB,
        run_id="r-identity",
        operation_dir=tmp_path / "journal",
        client=client,
    )
    pf = ops.preflight(**args)
    assert pf["ok"] is True
    assert pf["database_identity_source"] == "argument"
    assert pf["active_database"] == DB
    assert client.get_descriptor_calls, "preflight must use real _inspect_import snapshot"
    snapshot_calls = len(client.get_descriptor_calls)

    rejected = ops.import_request(
        **{**args, "database_name": "other-database"},
        request_id="req-mismatch",
        preflight_id=pf["preflight_id"],
    )
    assert rejected["status"] == "rejected"
    err_text = " ".join(str(e) for e in rejected["errors"])
    assert "preflight_scope_mismatch" in err_text or "resume_scope_mismatch" in err_text
    assert "database_name" in err_text
    assert "other-database" in err_text
    assert rejected.get("execution_mode") == "not_executed"
    assert len(client.get_descriptor_calls) == snapshot_calls


def test_preflight_and_import_tool_schema_describes_database_name():
    """Inspect the live FastMCP tool objects (not source comments)."""
    code = r"""
import json
from harness.tools.mcp.control_openlca import main as mcp_main
out = {}
for t in mcp_main.mcp._tool_manager.list_tools():
    if t.name in ("preflight_import_lci", "import_lci"):
        props = (t.parameters or {}).get("properties") or {}
        out[t.name] = {
            "description": t.description or "",
            "has_database_name_param": "database_name" in props,
            "param": props.get("database_name"),
        }
print(json.dumps(out, ensure_ascii=False))
"""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"OPENLCA_DATABASE_NAME", "OPENLCA_IPC_HOST", "OPENLCA_IPC_PORT"}
    }
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    for name in ("preflight_import_lci", "import_lci"):
        tool = payload[name]
        assert tool["has_database_name_param"]
        desc = tool["description"]
        assert "database_name" in desc
        assert "OPENLCA_DATABASE_NAME" in desc or "preflight_import_lci" in desc
        assert "config.toml" in desc or "preflight_import_lci" in desc