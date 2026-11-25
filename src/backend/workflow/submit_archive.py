"""Persist accepted submit payloads to attempt_N/submit.json (§3.8.4)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any


def archive_submit(
    agent_dir: Path,
    attempt: int,
    payload: dict[str, Any],
    *,
    live: Path | None = None,
) -> Path:
    """Move live submit.json or write an in-memory payload to the attempt archive path."""
    dest = agent_dir / f"attempt_{attempt}" / "submit.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if live is not None and live.is_file():
        if dest.is_file():
            dest.unlink()
        live.replace(dest)
        return dest
    text = json.dumps(payload, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=dest.parent, prefix=".submit-", delete=False
    ) as fh:
        fh.write(text)
        tmp = Path(fh.name)
    tmp.replace(dest)
    if live is not None:
        live.unlink(missing_ok=True)
    return dest