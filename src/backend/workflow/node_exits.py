"""Terminal exit mapping (§3.8.5)."""
from __future__ import annotations

from typing import Any


TERMINALS = ("done", "failed", "blocked", "redo_upstream")


def terminal_outcome(
    terminal: str,
    agent: str,
    submit: dict[str, Any],
    reason: str | None,
    *,
    pending_redo: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if terminal == "done":
        return {"kind": "passed"}
    if terminal == "blocked":
        return {"kind": "blocked", "reason": submit.get("reason") or reason or "blocked"}
    if terminal == "failed":
        if submit.get("verdict") == "terminate":
            return {"kind": "failed", "reason": submit.get("reason") or reason or "failed"}
        return {"kind": "failed", "reason": reason or submit.get("reason") or "failed"}
    if terminal == "redo_upstream":
        if pending_redo and isinstance(pending_redo.get("submit"), dict):
            redo = dict(pending_redo["submit"])
        elif pending_redo:
            redo = dict(pending_redo)
        else:
            redo = dict(submit)
        return {"kind": "redo_upstream", "redo": redo}
    return {"kind": "failed", "reason": f"unknown terminal {terminal!r}"}