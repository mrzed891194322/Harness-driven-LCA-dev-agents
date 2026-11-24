"""P1c: MCP wrapper returns env_database_mismatch when param disagrees with injection."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[5]


@pytest.fixture
def openlca_main(monkeypatch):
    monkeypatch.setenv("OPENLCA_DATABASE_NAME", "injected-db")
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "control_openlca_main_mismatch",
        REPO / "harness/tools/mcp/control_openlca/main.py",
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_env_database_mismatch_on_preflight(openlca_main):
    out = openlca_main.preflight_import_lci(
        lci_dir=str(REPO / "src/tests/t_harness/tools/control_openlca"),
        target_category="202606-harness-agent-LCA/trial",
        operation_dir=str(REPO),
        scope_id="scope-1",
        database_name="wrong-db",
    )
    assert out["status"] == "env_config_error"
    assert out["detail"]["code"] == "env_database_mismatch"
    assert out["detail"]["expected"] == "injected-db"
    assert out["detail"]["got"] == "wrong-db"