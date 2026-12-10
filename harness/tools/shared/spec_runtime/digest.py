"""outputs_digest: audit digest of resolved product slots (harness-arch-v6 §6.2)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

_HASH_CACHE: dict[tuple[str, int, int, int, int], str] = {}
_MISSING = "0" * 64


def _file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    cached = _HASH_CACHE.get(key)
    if cached is None:
        cached = _HASH_CACHE[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    return cached


def outputs_digest(slots: dict[str, Path], base: Path | None = None) -> str:
    """sha256 over sorted ``(slot, rel, sha256)`` rows; a missing slot or symlink hashes as zeros."""
    rows: list[tuple[str, str, str]] = []
    for slot, target in slots.items():
        rel = target.relative_to(base).as_posix() if base and target.is_relative_to(base) else target.name
        if not target.exists() or target.is_symlink():
            rows.append((slot, rel, _MISSING))
        elif target.is_file():
            rows.append((slot, rel, _file_sha256(target)))
        else:
            for path in sorted(target.rglob("*")):
                sub = f"{rel}/{path.relative_to(target).as_posix()}"
                if path.is_symlink():
                    rows.append((slot, sub, _MISSING))
                elif path.is_file():
                    rows.append((slot, sub, _file_sha256(path)))
    rows.sort()
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
