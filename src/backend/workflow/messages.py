"""Node-internal message records (harness-arch-v6 §5.3, D12, D22 O6).

Every accepted ``send`` is written to ``runs/<workflow>/<node>/messages/<seq>-<from>-to-<to>.json``; each
file the message lists is snapshotted to ``messages/files/<sha8>/`` for audit. The receiver is granted read
on the listed workspace path (cumulative within the node). Agents can read neither directory (§4.5).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from backend.workflow import layout


def _tree_sha(path: Path) -> str:
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    rows = [(p.relative_to(path).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(path.rglob("*")) if p.is_file() and not p.is_symlink()]
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()


def snapshot(workspace: Path, key: str, rel: str) -> dict[str, str]:
    src = workspace / rel
    if not src.exists() or src.is_symlink():
        return {"sha256": "", "snapshot": ""}
    sha = _tree_sha(src)
    dest = layout.message_files_dir(workspace, key) / sha[:8] / src.name
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, symlinks=True) if src.is_dir() else shutil.copy2(src, dest)
    return {"sha256": sha, "snapshot": dest.relative_to(workspace).as_posix()}


def record(workspace: Path, key: str, seq: int, envelope: dict[str, Any], *,
           reviewed_digest: str = "") -> dict[str, Any]:
    msg = dict(envelope["message"])
    sender = envelope["from"]
    files = []
    for item in msg.get("files") or []:
        files.append({**item, **snapshot(workspace, key, item["path"])})
    rec = {"seq": seq, "from": sender, "to": msg["to"], "intent": msg["intent"], "for_spec": msg.get("for_spec"),
           "round": envelope.get("round"), "sent_at": envelope.get("sent_at"), "body": msg.get("body", ""),
           "files": files}
    for k in ("verdict", "reason"):
        if k in msg:
            rec[k] = msg[k]
    if reviewed_digest:
        rec["reviewed_digest"] = reviewed_digest
    path = layout.messages_dir(workspace, key) / f"{seq:03d}-{sender}-to-{msg['to']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rec["path"] = path.relative_to(workspace).as_posix()
    return rec


def load_all(workspace: Path, key: str) -> list[dict[str, Any]]:
    folder = layout.messages_dir(workspace, key)
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out
