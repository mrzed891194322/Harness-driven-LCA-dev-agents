"""Settle guard phase is forwarded into workflow events."""

from __future__ import annotations

import json

from backend.workflow.events import EventLog
from backend.workflow.pi_driver import _SettleStream
from tests.t_workflow.test_pi_driver import _req, _setup


class _CollectRuntime:
    def __init__(self):
        self.handlers: list = []

    def add_event_handler(self, handler):
        self.handlers.append(handler)

    def remove_event_handler(self, handler):
        self.handlers.remove(handler)

    def emit_settle(self, session_key: str, *, phase: str):
        for handler in self.handlers:
            handler(
                "turn.event",
                {
                    "session_key": session_key,
                    "kind": "settle",
                    "settle_kind": "same_tool_limit",
                    "detail": "same_tool_limit_soft: demo",
                    "ts": "2026-01-01T00:00:00Z",
                    "phase": phase,
                },
            )


def test_settle_stream_forwards_phase(wf_root):
    node = _setup(wf_root)
    runtime = _CollectRuntime()
    req = _req(wf_root, node, agent="executor")
    ws = wf_root / "workspace"
    events = EventLog(ws)
    stream = _SettleStream(runtime, req.session_key, req, events)
    runtime.emit_settle(req.session_key, phase="soft")
    stream.close()
    lines = [json.loads(line) for line in events.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(rec.get("phase") == "soft" for rec in lines)