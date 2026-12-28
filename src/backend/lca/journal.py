"""Append-only per-run operational record, independent of the GUI event window."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

# Avoid storing credentials in logs, including common forms inside JSON tool text.
_SECRET = r"(?:api[_-]?key|(?:access|refresh|auth|id)[_-]?token|password|authorization|cookie|client[_-]?secret|secret[_-]?key|private[_-]?key|token)"
_FIELD = re.compile(_SECRET, re.I)
_VALUE = re.compile(
    rf"""(?i)(\b{_SECRET}["']?\s*[:=]\s*["']?)(?:(?:bearer|basic)\s+)?[^"',\s;&}}]+"""
)
_BEARER = re.compile(
    r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}|\bsk-[a-zA-Z0-9_-]{10,}"
)


def scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: "[redacted]" if _FIELD.fullmatch(str(k)) else scrub(v)
            for k, v in value.items()
            if k not in ("thinking", "reasoning_content", "thinkingSignature")
        }
    if isinstance(value, (tuple, list)):
        return [scrub(x) for x in value]
    if isinstance(value, str):
        return _BEARER.sub("[redacted]", _VALUE.sub(r"\1[redacted]", value))
    return value


class Journal:
    def __init__(self, folder: Path, project: str, workflow: str):
        self.path = folder / "logs.jsonl"
        self.path.touch(mode=0o600, exist_ok=False)
        self.context = {
            "run_id": folder.name,
            "project_id": project,
            "workflow": workflow,
        }
        self.seq = 0
        self.lock = Lock()

    def append(self, kind: str, /, **details) -> str:
        with self.lock:
            timestamp = datetime.now(UTC).isoformat()
            entry = {
                **scrub(details),
                **self.context,
                "type": kind,
                "seq": self.seq + 1,
                "time": timestamp,
            }
            line = json.dumps(
                entry, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            # str.splitlines also recognises NEL and Unicode line/paragraph separators.
            for ch in ("\x85", "\u2028", "\u2029"):
                line = line.replace(ch, f"\\u{ord(ch):04x}")
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            self.seq += 1
            return timestamp
