"""outputs_digest (§3.8.2)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import Node, Spec

_HASH_CACHE: dict[tuple[str, int, int, int, int], str] = {}


def _file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    cached = _HASH_CACHE.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    _HASH_CACHE[key] = digest
    return digest


def declared_path_ok(workspace: Path, node: Node, path: Path) -> bool:
    base = layout.artifacts_root_for_submit(workspace, node)
    return path.is_relative_to(base) and ".." not in path.parts and path.resolve() == workspace.resolve() / path.relative_to(workspace)


def _slot_entries(workspace: Path, node: Node, prod, spec: Spec) -> list[tuple[str, str, str]]:
    target = layout.produce_target(workspace, node, prod.path)
    slot = (getattr(prod, "output", "") or "main").strip() or "main"
    rows: list[tuple[str, str, str]] = []
    if (spec.format == "package" and not declared_path_ok(workspace, node, target)) or not target.exists():
        rows.append((slot, prod.path, "0" * 64))
        return rows
    if target.is_file():
        rel = prod.path
        rows.append((slot, rel, _file_sha256(target)))
        return rows
    for path in sorted(target.rglob("*")):
        if spec.format == "package" and path.is_symlink():
            rows.append((slot, f"{prod.path}/{path.relative_to(target)}", "0" * 64))
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(target).as_posix()
        rows.append((slot, f"{prod.path.rstrip('/')}/{rel}", _file_sha256(path)))
    return rows


def outputs_digest(workspace: Path, node: Node, specs: dict[str, Spec]) -> str:
    """Digest all produce slots: sorted (slot, rel_posix, sha256) tuples → JSON → sha256."""
    tuples: list[tuple[str, str, str]] = []
    seen_slot: set[tuple[str, str]] = set()
    for prod in node.produces:
        spec = specs.get(prod.spec)
        if spec is None:
            continue
        key = (getattr(prod, "output", None) or "main", prod.path)
        if key in seen_slot:
            continue
        seen_slot.add(key)
        tuples.extend(_slot_entries(workspace, node, prod, spec))
    tuples.sort()
    payload = json.dumps(tuples, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()