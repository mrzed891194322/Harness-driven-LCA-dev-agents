"""v5: check path arguments of openLCA tools against the calling agent's read/write scope.

The host passes the agent's globs as JSON in WORKFLOW_READ_GLOBS / WORKFLOW_WRITE_GLOBS / WORKFLOW_DENIED_WRITE_GLOBS.
Without them (standalone use) nothing is enforced. Paths are resolved (symlinks followed) first.
"""
from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
from typing import Any

READ_ARGS = ("lci_dir",)
WRITE_ARGS = ("operation_dir",)


class PathScopeError(PermissionError):
    pass


def _globs(name: str) -> list[str] | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return [str(g) for g in json.loads(raw)]


def _match(path: str, globs: list[str]) -> bool:
    for g in globs:
        if fnmatch.fnmatchcase(path, g):
            return True
        if g.endswith("/**") and path == g[:-3]:
            return True
    return False


def _private_read_allowed(target: Path, denies: list[Path], grants: list[Path]) -> bool:
    for pattern in denies:
        if any(part != "*" and part != actual for part, actual in zip(pattern.parts, target.parts)):
            continue
        if len(target.parts) < len(pattern.parts):
            return False
        deny = Path(*target.parts[:len(pattern.parts)])
        if not any(target.is_relative_to(grant) and grant.is_relative_to(deny)
                   and (grant != deny or "*" in pattern.parts) for grant in grants):
            return False
    return True


def check_path_args(params: dict[str, Any]) -> None:
    read, write = _globs("WORKFLOW_READ_GLOBS"), _globs("WORKFLOW_WRITE_GLOBS")
    if read is None and write is None:
        return
    denied = _globs("WORKFLOW_DENIED_WRITE_GLOBS") or []
    write = write or []
    read = (read or []) + write
    denies = [Path(g.removesuffix("/**")).resolve() for g in _globs("WORKFLOW_DENIED_READ_GLOBS") or []]
    base = Path(os.environ.get("WORKFLOW_WORKSPACE_ROOT") or Path.cwd())
    real_base = base.resolve()

    def anchored(path: Path) -> Path:
        return real_base / path.relative_to(base) if path.is_relative_to(base) else path

    read = [str(anchored(Path(g))) for g in read]
    grants = []
    for glob in _globs("WORKFLOW_RESULT_READ_GRANTS") or []:
        root = Path(glob.removesuffix("/**"))
        resolved = root.resolve()
        if resolved == anchored(root):
            grants.append(resolved)
    for key in READ_ARGS + WRITE_ARGS:
        value = params.get(key)
        if not value:
            continue
        resolved = str(Path(str(value)).expanduser().resolve())
        if key in WRITE_ARGS:
            if not _match(resolved, write) or _match(resolved, denied):
                raise PathScopeError(f"{key}={value} 不在本 agent 的写入范围内（解析为 {resolved}）")
        elif (not _match(resolved, read) or (denies and ".." in Path(value).parts)
              or not _private_read_allowed(Path(resolved), denies, grants)):
            raise PathScopeError(f"{key}={value} 不在本 agent 的读取范围内（解析为 {resolved}）")
