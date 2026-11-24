"""outputs_digest (§3.8.2)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import Node, Spec

_HASH_CACHE: dict[tuple[str, int, int], str] = {}


def _file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    cached = _HASH_CACHE.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    _HASH_CACHE[key] = digest
    return digest


def _slot_entries(workspace: Path, node: Node, prod, spec: Spec) -> list[tuple[str, str, str]]:
    target = layout.produce_target(workspace, node, prod.path)
    slot = (getattr(prod, "output", "") or "main").strip() or "main"
    rows: list[tuple[str, str, str]] = []
    if not target.exists():
        rows.append((slot, prod.path, "0" * 64))
        return rows
    if target.is_file():
        rel = prod.path
        rows.append((slot, rel, _file_sha256(target)))
        return rows
    for path in sorted(target.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(target).as_posix()
        rows.append((slot, f"{prod.path.rstrip('/')}/{rel}", _file_sha256(path)))
    return rows


def outputs_digest(workspace: Path, node: Node, specs: dict[str, Spec]) -> str:
    """Digest all produce slots: sorted (slot, rel_posix, sha256) tuples → JSON → sha256."""
    tuples: list[tuple[str, str, str]] = []
    seen_spec: set[str] = set()
    for prod in node.produces:
        spec = specs.get(prod.spec)
        if spec is None:
            continue
        if spec.id in seen_spec:
            continue
        seen_spec.add(spec.id)
        tuples.extend(_slot_entries(workspace, node, prod, spec))
    tuples.sort()
    payload = json.dumps(tuples, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()