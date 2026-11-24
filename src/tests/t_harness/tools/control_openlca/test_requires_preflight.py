"""P1c: pi_driver startup preflight for OPENLCA_DATABASE_NAME (no live IPC)."""
from __future__ import annotations

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_node
from backend.workflow.pi_driver import ENV_DATABASE_NAME_MISSING, PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO, node_ref

MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


class RecordingRuntime:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def request(self, method, params=None, *, timeout=0):
        self.calls.append((method, params or {}))
        return {}


def _req(node, agent: str) -> TurnRequest:
    ws = REPO / ".local/spec-v21-impl/preflight-test-ws"
    ws.mkdir(parents=True, exist_ok=True)
    return TurnRequest(
        node=node,
        agent=agent,
        attempt=1,
        prompt="x",
        workspace=ws,
        run_id="run-preflight",
        session_key=f"{node.run_key}.{agent}",
        resume=False,
        extra={"system": ""},
    )


@pytest.mark.parametrize("agent", ["executor", "reviewer"])
def test_missing_database_name_blocks_session_create(monkeypatch, agent):
    monkeypatch.delenv("OPENLCA_DATABASE_NAME", raising=False)
    monkeypatch.setattr("backend.settings.load_flat", lambda _root: {})
    node = load_node(REPO, node_ref("lca-mapping"))
    rt = RecordingRuntime()
    driver = PiDriver(REPO, MODEL, runtime=rt)
    result = driver.run_turn(_req(node, agent))
    assert result.abort_reason == ENV_DATABASE_NAME_MISSING
    assert not any(m == "session.create" for m, _ in rt.calls)


def test_fixture_database_name_allows_launch_spec(monkeypatch):
    monkeypatch.setenv("OPENLCA_DATABASE_NAME", "ecoinvent-fixture-db")
    node = load_node(REPO, node_ref("lca-mapping"))
    driver = PiDriver(REPO, MODEL, runtime=RecordingRuntime())
    spec, _ = driver.launch_spec(_req(node, "executor"))
    assert "mcp__control_openlca__preflight_import_lci" in spec.permission_policy.allowed_tools
    binding = spec.mcp_bindings["control_openlca"]["env"]
    assert binding.get("OPENLCA_DATABASE_NAME") == "ecoinvent-fixture-db"