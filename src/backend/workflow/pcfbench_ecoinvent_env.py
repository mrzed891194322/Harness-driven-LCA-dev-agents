"""Host-side env for the pcfbench_ecoinvent MCP binding only."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from harness.tools.shared.pcfbench_ecoinvent.paths import (
    default_embeddings_dir,
    default_keyfile,
    default_picklist_path,
)


def enrich_pcfbench_ecoinvent_binding(
    binding: dict[str, Any],
    *,
    project_root: Path,
    state_file: Path,
) -> None:
    env = dict(binding.get("env") or {})
    env["PCFB_ECOINVENT_PICKLIST"] = str(
        default_picklist_path(project_root).resolve()
    )
    env["PCFB_ECOINVENT_CACHE_DIR"] = str(
        default_embeddings_dir(project_root).resolve()
    )
    env["PCFB_ECOINVENT_STATE_FILE"] = str(state_file.resolve())
    keyfile = os.environ.get("PCFB_ECOINVENT_KEYFILE", "").strip()
    env["PCFB_ECOINVENT_KEYFILE"] = str(
        (Path(keyfile).expanduser() if keyfile else default_keyfile()).resolve()
    )
    binding["env"] = env
