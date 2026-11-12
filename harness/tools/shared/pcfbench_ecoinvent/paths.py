"""Default paths for vendored picklist and embedding cache."""

from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    raise RuntimeError("Could not locate project root")


def default_picklist_path(root: Path | None = None) -> Path:
    base = root or project_root()
    return base / ".benchmark" / "lci" / "pcfbench_official" / "ecoinvent_picklist.jsonl"


def default_embeddings_dir(root: Path | None = None) -> Path:
    base = root or project_root()
    return base / ".cache" / "benchmark" / "pcfbench" / "ecoinvent"


def default_keyfile() -> Path:
    raw = os.environ.get("PCFB_ECOINVENT_KEYFILE", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".config" / "harness-agent-lca" / "pcfbench-ecoinvent-gemini.key"


PICKLIST_KNOWLEDGE_FILENAME = "ecoinvent_picklist.jsonl"
