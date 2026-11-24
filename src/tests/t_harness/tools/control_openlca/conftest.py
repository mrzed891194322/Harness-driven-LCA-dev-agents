from __future__ import annotations

import pytest

from harness.tools.shared.control_openlca import category


@pytest.fixture(autouse=True)
def _control_openlca_mcp_stdio(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Offline tests invoke v2 tools directly; emulate MCP server process env."""
    monkeypatch.setenv("LCA_CONTROL_OPENLCA_MCP", "1")
    monkeypatch.setenv("LCA_IPC_LOCK_ROOT", str(tmp_path / "ipc-locks"))
    monkeypatch.setattr(category, "_CONFIG_FILE", tmp_path / "config.toml")
    (tmp_path / "config.toml").write_text("[openlca]\n")
    category.configured_database_name.cache_clear()
    yield
    category.configured_database_name.cache_clear()
