"""Read-only projection of a run journal for the panel's activity stream."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from .journal import scrub

LIMIT = 300
DETAIL_LIMIT = 6000
COMMON = ("seq", "time", "node", "agent", "turn_id")
FIELDS = {
    "node": ("message",),
    "turn": ("sequence",),
    "send": ("to", "message"),
    "checkpoint": ("to", "key", "version", "revision", "digest"),
    "delivery": ("to", "key", "version", "revision", "digest"),
    "rejected": ("tool", "error", "errors", "reason", "message"),
    "run_end": ("status", "reason", "version"),
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def _detail(item: dict, name: str, value: Any) -> None:
    text = _text(scrub(value))
    if len(text) > DETAIL_LIMIT:
        text = text[:DETAIL_LIMIT]
        item.setdefault("truncated", []).append(name)
    item[name] = text


def _pick(entry: dict, fields=()) -> dict:
    return {k: entry[k] for k in (*COMMON, *fields) if k in entry}


def _failed(entry: dict) -> bool:
    result = entry.get("result")
    return entry.get("ok") is False or (
        isinstance(result, dict)
        and (result.get("ok") is False or result.get("accepted") is False)
    )


def _error(result: Any) -> str:
    if isinstance(result, dict):
        for key in ("error", "errors", "message"):
            if result.get(key):
                return _text(scrub(result[key]))[:1000]
    return _text(scrub(result))[:1000]


def _project(path: Path) -> dict:
    items: list[dict] = []
    calls: dict[tuple, dict] = {}
    turns: dict[str, dict] = {}

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        for index, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                if not line.endswith(b"\n"):
                    break  # The writer may still be appending the last record.
                raise
            if not isinstance(entry, dict):
                continue
            kind = entry.get("type")
            entry.setdefault("seq", index)
            turn_id = entry.get("turn_id")

            if kind in ("run_start", "workspace_ready", "artifact"):
                continue
            if kind == "model_start":
                turn = turns.get(turn_id) if isinstance(turn_id, str) else None
                if turn is not None and entry.get("model"):
                    turn["model"] = entry["model"]
                continue
            if kind == "model_end":
                for (call_turn, _), call in calls.items():
                    if call_turn == turn_id:
                        call["ended"] = True
                if entry.get("status") == "error":
                    item = _pick(entry, ("status", "error_kind"))
                    item["type"] = "error"
                    items.append(item)
                continue

            if kind in ("tool_call", "tool_result"):
                call_id = entry.get("call_id")
                key = (turn_id, call_id)
                if kind == "tool_call":
                    item = {
                        **_pick(entry, ("tool", "call_id")),
                        "type": "tool",
                        "state": "pending",
                    }
                    args = entry.get("args")
                    if args not in (None, {}, [], ""):
                        _detail(item, "args", args)
                    items.append(item)
                    if call_id:
                        calls[key] = item
                    continue
                item = calls.get(key) if call_id else None
                if item is None:
                    item = {**_pick(entry, ("tool", "call_id")), "type": "tool"}
                    items.append(item)
                failed = _failed(entry)
                item["state"] = (
                    "err" if failed else "ok" if entry.get("ok") is True else "unknown"
                )
                if entry.get("duration_ms") is not None:
                    item["duration_ms"] = entry["duration_ms"]
                if entry.get("result") is not None:
                    _detail(item, "result", entry["result"])
                if failed:
                    item["error"] = _error(entry.get("result"))
                continue

            if kind == "run_end" and entry.get("status") == "committed":
                continue
            if kind in FIELDS:
                item = {**_pick(entry, FIELDS[kind]), "type": kind}
                items.append(item)
                if kind == "turn" and turn_id:
                    turns[turn_id] = item
            elif isinstance(kind, str):
                # Preserve visibility of other operational events without exposing
                # arbitrary archived payloads.
                items.append({**_pick(entry), "type": kind})

    visible = items[-LIMIT:]
    context = None
    if len(items) > LIMIT and visible and visible[0].get("agent"):
        first = visible[0]
        if first["type"] != "turn":
            for previous in reversed(items[: len(items) - LIMIT]):
                if previous["type"] == "node":
                    break
                if previous["type"] == "turn":
                    if previous.get("node") == first.get("node") and previous.get(
                        "agent"
                    ) == first.get("agent"):
                        context = previous
                    break

    return scrub(
        {
            "available": True,
            "items": visible,
            "context": context,
            "total": len(items),
            "summary": _summarize(items),
        }
    )


def _summarize(items: list[dict]) -> list[dict]:
    """Summarize the whole run by agent turn for the side panel."""
    groups: list[dict] = []
    current = None
    for index, item in enumerate(items):
        kind = item["type"]
        if kind in ("node", "run_end"):
            current = None
            continue
        agent = item.get("agent")
        if not agent:
            continue
        node = item.get("node") or ""
        turn_id = item.get("turn_id")
        if (
            kind == "turn"
            or current is None
            or current["node"] != node
            or current["agent"] != agent
            or (turn_id and current["turn_id"] and turn_id != current["turn_id"])
        ):
            current = {
                "key": str(item.get("seq", index + 1)),
                "node": node,
                "agent": agent,
                "turn_id": turn_id or "",
                "sequence": item.get("sequence"),
                "tools": 0,
                "errors": 0,
                "pending": [],
                "status": "none",
                "to": "",
            }
            groups.append(current)
        if kind == "tool":
            current["tools"] += 1
            if item.get("state") == "err":
                current["errors"] += 1
            if item.get("state") == "pending" and not item.get("ended"):
                current["pending"].append(item.get("tool") or "")
        elif kind == "error":
            current["errors"] += 1
        elif kind == "rejected":
            current["status"] = "rejected"
        elif kind == "send":
            current["status"] = "sent"
            current["to"] = str(item.get("to") or "")
        elif kind in ("delivery", "checkpoint"):
            current["status"] = kind
    return groups


@lru_cache(maxsize=8)
def _cached(path: Path, signature: tuple) -> dict:
    return _project(path)


def read_activity(path: Path, run_id: str) -> dict:
    if path.resolve() != path:
        raise ValueError("运行日志路径无效")
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {
            "run_id": run_id,
            "available": False,
            "items": [],
            "context": None,
            "total": 0,
        }
    signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return {**_cached(path, signature), "run_id": run_id}
