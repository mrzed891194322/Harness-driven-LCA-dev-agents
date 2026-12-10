"""Orchestrator exits (harness-arch-v6 §6.1, D6): fixed in host code, declared by no spec.

``deliver`` has four exits. ``submit`` → node ``passed`` after the product spec checks pass (I1);
``blocked`` / ``failed`` end the node; ``redo_upstream`` hands the payload to the outer queue (D10, I7).
Validation here reads only the payload (I5).
"""
from __future__ import annotations

from typing import Any

TERMINALS = ("done", "failed", "blocked", "redo_upstream")
EXITS = ("submit", "blocked", "redo_upstream", "failed")
EXIT_REQUIRED: dict[str, tuple[str, ...]] = {
    "submit": ("summary",),
    "blocked": ("reason",),
    "redo_upstream": ("target_node", "artifact", "field", "evidence", "requested_change"),
    "failed": ("reason",),
}
MIN_REASON_LEN = 20
_TEXT = {"type": "string", "maxLength": 8000}

DELIVER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["exit"],
    "properties": {
        "exit": {"type": "string", "enum": list(EXITS),
                 "description": "submit=交付（宿主跑产物校验）；blocked=缺关键依据；redo_upstream=请上游重做；failed=无法返工解决"},
        "summary": {**_TEXT, "description": "submit：做了什么、产物在哪、未决不确定处"},
        "reason": {**_TEXT, "description": "blocked（≥20 字）/ failed：原因"},
        "target_node": {"type": "string", "description": "redo_upstream：本工作流已完成的上游节点 id"},
        "artifact": {"type": "string"},
        "field": {"type": "string"},
        "evidence": _TEXT,
        "requested_change": _TEXT,
    },
}
NODE_STATUS_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False, "properties": {}}


def deliver_errors(payload: dict[str, Any], *, redo_targets: list[str], redos_left: int) -> list[str]:
    exit_ = payload.get("exit")
    if exit_ not in EXITS:
        return [f"exit 必须是 {list(EXITS)} 之一"]
    errors = [f"exit={exit_} 需要 {k}" for k in EXIT_REQUIRED[exit_] if not str(payload.get(k) or "").strip()]
    extra = sorted(set(payload) - {"exit", *EXIT_REQUIRED[exit_]})
    if extra:
        errors.append(f"exit={exit_} 不接受字段 {extra}")
    if exit_ == "blocked" and len(str(payload.get("reason") or "").strip()) < MIN_REASON_LEN:
        errors.append(f"blocked 的 reason 至少 {MIN_REASON_LEN} 字")
    if exit_ == "redo_upstream":
        if payload.get("target_node") not in redo_targets:
            errors.append(f"target_node 必须是允许回溯的已完成上游节点：{redo_targets}")
        if redos_left <= 0:
            errors.append("本工作流的 max_redos 已用完")
    return errors


def terminal_outcome(payload: dict[str, Any]) -> dict[str, Any]:
    """Node outcome of an accepted ``deliver`` (``submit`` only after the host checks passed)."""
    exit_ = payload.get("exit")
    if exit_ == "submit":
        return {"kind": "passed", "reason": str(payload.get("summary") or "")[:500]}
    if exit_ == "blocked":
        return {"kind": "blocked", "reason": str(payload.get("reason") or "blocked")}
    if exit_ == "failed":
        return {"kind": "failed", "reason": str(payload.get("reason") or "failed"), "code": "orchestrator_failed"}
    if exit_ == "redo_upstream":
        return {"kind": "redo_upstream", "redo": {k: payload[k] for k in EXIT_REQUIRED["redo_upstream"]}}
    return {"kind": "failed", "reason": f"unknown exit {exit_!r}"}
