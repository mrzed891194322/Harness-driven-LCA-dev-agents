"""Protocol version handshake against a fake NDJSON connection (no live pi-runtime)."""
from __future__ import annotations

import json
import queue
from typing import Any

import pytest

from backend.pi_client.process import PROTOCOL_VERSION, PiRuntimeClient, RuntimeProtocolMismatch


class _FakeRuntimeConnection:
    def __init__(self, protocol_version: int) -> None:
        self._protocol_version = protocol_version
        self._responses: queue.Queue[str] = queue.Queue()

    def send(self, line: str) -> None:
        req = json.loads(line.strip())
        method = str(req.get("method") or "")
        rid = str(req.get("id") or "")
        if method == "protocol.version":
            result: dict[str, Any] = {"version": self._protocol_version}
        elif method == "client.hello":
            result = {"pid": 4242}
        else:
            result = {}
        self._responses.put(
            json.dumps({"type": "res", "id": rid, "ok": True, "result": result}, ensure_ascii=False)
        )

    def lines(self):
        while True:
            yield self._responses.get()

    def close(self, grace: float) -> None:
        del grace

    @property
    def pid(self) -> int:
        return 4242


@pytest.fixture
def project_root(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 't'\n", encoding="utf-8")
    return tmp_path


def test_protocol_handshake_rejects_stale_runtime(project_root):
    client = PiRuntimeClient(project_root, private=False)
    client._open = lambda: _FakeRuntimeConnection(1)  # type: ignore[method-assign]
    with pytest.raises(RuntimeProtocolMismatch, match="期望 2"):
        client._ensure_connected()


def test_protocol_handshake_accepts_current_runtime(project_root):
    client = PiRuntimeClient(project_root, private=False)
    client._open = lambda: _FakeRuntimeConnection(PROTOCOL_VERSION)  # type: ignore[method-assign]
    conn = client._ensure_connected()
    assert conn is not None
    client.close(grace=0)