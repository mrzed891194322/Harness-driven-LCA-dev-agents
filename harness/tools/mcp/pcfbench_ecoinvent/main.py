# ruff: noqa: E402
"""MCP: PCFBench ecoinvent picklist search + inspect."""
from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

PROJECT_ROOT = next(
    parent
    for parent in Path(__file__).resolve().parents
    if (parent / "pyproject.toml").is_file()
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from harness.tools.shared.pcfbench_ecoinvent.descriptions import (  # noqa: E402
    INSPECT_DESCRIPTION,
    SEARCH_DESCRIPTION,
)
from harness.tools.shared.pcfbench_ecoinvent.library import (  # noqa: E402
    DEFAULT_KEYWORD_LIMIT,
    MaterialLibrary,
)
from harness.tools.shared.pcfbench_ecoinvent.tracker import SearchMaterialTracker  # noqa: E402

mcp = MCPServer("pcfbench_ecoinvent", instructions=SEARCH_DESCRIPTION)


def _env_path(name: str) -> Path:
    raw = os.environ.get(name, "").strip()
    if not raw:
        raise RuntimeError(f"Missing required env {name} for pcfbench_ecoinvent MCP")
    return Path(raw)


@lru_cache(maxsize=1)
def _library() -> MaterialLibrary:
    picklist = _env_path("PCFB_ECOINVENT_PICKLIST")
    cache_dir = _env_path("PCFB_ECOINVENT_CACHE_DIR")
    return MaterialLibrary.load(picklist, cache_dir)


@lru_cache(maxsize=1)
def _tracker() -> SearchMaterialTracker:
    state = os.environ.get("PCFB_ECOINVENT_STATE_FILE", "").strip()
    keyfile = os.environ.get("PCFB_ECOINVENT_KEYFILE", "").strip()
    return SearchMaterialTracker(
        _library(),
        state_path=Path(state) if state else None,
        keyfile=Path(keyfile) if keyfile else None,
    )


@mcp.tool(description=SEARCH_DESCRIPTION)
def search_ecoinvent(
    keyword_queries: list[str],
    vector_queries: list[str],
    max_keyword_search_results: int = DEFAULT_KEYWORD_LIMIT,
    max_vector_search_results: int = 10,
) -> dict[str, Any]:
    return _tracker().search_materials(
        keyword_queries=keyword_queries,
        vector_queries=vector_queries,
        max_keyword_search_results=max_keyword_search_results,
        max_vector_search_results=max_vector_search_results,
    )


@mcp.tool(description=INSPECT_DESCRIPTION)
def inspect_ecoinvent(material_names: list[str]) -> list[dict[str, Any]]:
    return _tracker().inspect_materials(material_names)


if __name__ == "__main__":
    mcp.run()
