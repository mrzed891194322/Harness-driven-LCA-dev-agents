"""Per-case search tracker with optional JSON persistence."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from harness.tools.shared.pcfbench_ecoinvent.embed import vector_requires_credentials
from harness.tools.shared.pcfbench_ecoinvent.paths import default_keyfile
from harness.tools.shared.pcfbench_ecoinvent.library import (
    DEFAULT_KEYWORD_LIMIT,
    MaterialLibrary,
)

logger = logging.getLogger(__name__)

# Characters of product_information echoed per search candidate (full text: inspect).
INFO_EXCERPT_CHARS = 200
# Append-only per-role call log next to the tracker state file (offline audit only).
CALL_LOG_NAME = "pcfbench_ecoinvent_calls.jsonl"


def info_excerpt(text: str, limit: int = INFO_EXCERPT_CHARS) -> str:
    """First ``limit`` chars of product_information, cut on whitespace, with an ellipsis."""
    flat = " ".join((text or "").split())
    if len(flat) <= limit:
        return flat
    cut = flat[:limit]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:") + "…"


class SearchMaterialTracker:
    def __init__(
        self,
        material_library: MaterialLibrary,
        *,
        state_path: Path | None = None,
        keyfile: Path | None = None,
    ) -> None:
        self.material_library = material_library
        self._keyfile = keyfile
        self._state_path = state_path
        self._executed_keyword_queries: set[str] = set()
        self._executed_vector_queries: set[str] = set()
        self._returned_material_ids: set[str] = set()
        if state_path and state_path.is_file():
            self._load_state(state_path)

    @property
    def call_log_path(self) -> Path | None:
        if not self._state_path:
            return None
        return self._state_path.with_name(CALL_LOG_NAME)

    def _log_call(self, tool: str, record: dict[str, Any]) -> None:
        """Append one audit row; never changes tool output and never raises."""
        path = self.call_log_path
        if path is None:
            return
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "tool": tool, **record}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:  # audit trail must not break the search tool
            logger.warning("pcfbench_ecoinvent call log write failed: %s", exc)

    def _load_state(self, path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        self._executed_keyword_queries = set(data.get("executed_keyword_queries") or [])
        self._executed_vector_queries = set(data.get("executed_vector_queries") or [])
        self._returned_material_ids = set(data.get("returned_material_ids") or [])

    def _persist(self) -> None:
        if not self._state_path:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "executed_keyword_queries": sorted(self._executed_keyword_queries),
            "executed_vector_queries": sorted(self._executed_vector_queries),
            "returned_material_ids": sorted(self._returned_material_ids),
        }
        self._state_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def _ensure_vector_ready(self, vector_queries: list[str]) -> None:
        if not vector_requires_credentials(vector_queries):
            return
        key_path = self._keyfile or default_keyfile()
        if not key_path.is_file():
            raise RuntimeError(
                f"Vector search requires Gemini credentials at {key_path} "
                "(set PCFB_ECOINVENT_KEYFILE on the host)."
            )
        if self.material_library._embeddings is None:  # noqa: SLF001
            raise RuntimeError(
                "Vector search requires aligned precomputed embeddings; "
                "run build_ecoinvent_picklist_embeddings.py"
            )

    def search_materials(
        self,
        keyword_queries: list[str],
        vector_queries: list[str],
        max_keyword_search_results: int = DEFAULT_KEYWORD_LIMIT,
        max_vector_search_results: int = 10,
    ) -> dict[str, Any]:
        new_keyword_queries = [
            q for q in keyword_queries if q not in self._executed_keyword_queries
        ]
        new_vector_queries = [
            q for q in vector_queries if q not in self._executed_vector_queries
        ]

        if not new_keyword_queries and not new_vector_queries:
            logger.info("All provided keyword/vector queries have already been executed.")
            self._log_call(
                "search_ecoinvent",
                {
                    "keyword_queries": list(keyword_queries),
                    "vector_queries": list(vector_queries),
                    "outcome": "all_already_executed",
                    "returned": [],
                },
            )
            return {
                "search_results": (
                    "All queries have already been executed. Submit new "
                    "queries or use the existing results."
                )
            }

        self._ensure_vector_ready(new_vector_queries)

        logger.info(
            "Searching library with NEW keywords: %s | NEW vectors: %s",
            new_keyword_queries,
            new_vector_queries,
        )

        routed_results = self.material_library.search_combined_routed(
            keyword_queries=new_keyword_queries,
            vector_queries=new_vector_queries,
            max_keyword_search_results=max_keyword_search_results,
            max_vector_search_results=max_vector_search_results,
            keyfile=self._keyfile,
        )

        novel_routed = [
            (m, keys)
            for m, keys in routed_results
            if m.activity_uuid_product_uuid not in self._returned_material_ids
        ]
        novel_results = [m for m, _keys in novel_routed]
        route_queries = {f"kw{i}": q for i, q in enumerate(new_keyword_queries, start=1)}
        route_queries.update(
            {f"vec{i}": q for i, q in enumerate(new_vector_queries, start=1)}
        )

        already_executed_keyword = [
            q for q in keyword_queries if q in self._executed_keyword_queries
        ]
        already_executed_vector = [
            q for q in vector_queries if q in self._executed_vector_queries
        ]

        self._executed_keyword_queries.update(new_keyword_queries)
        self._executed_vector_queries.update(new_vector_queries)
        self._returned_material_ids.update(
            m.activity_uuid_product_uuid for m in novel_results
        )
        self._persist()

        self._log_call(
            "search_ecoinvent",
            {
                "keyword_queries": list(keyword_queries),
                "vector_queries": list(vector_queries),
                "new_keyword_queries": new_keyword_queries,
                "new_vector_queries": new_vector_queries,
                "routes": route_queries,
                "outcome": "results" if novel_results else "no_new_items",
                "matched_total": len(routed_results),
                "returned": [
                    {"reference_product_name": m.reference_product_name, "matched_by": keys}
                    for m, keys in novel_routed
                ],
            },
        )

        if not novel_results:
            logger.info("Search returned materials, but all have already been provided previously.")
            return {
                "search_results": (
                    "No new items found for the provided queries. All "
                    "retrieved items have already been retrieved previously."
                )
            }

        out: dict[str, Any] = {
            "search_results": [m.reference_product_name for m in novel_results],
            "candidates": [
                {
                    "reference_product_name": m.reference_product_name,
                    "product_information_excerpt": info_excerpt(m.product_information),
                    "matched_by": keys,
                }
                for m, keys in novel_routed
            ],
            "routes": route_queries,
        }
        if already_executed_keyword:
            out["already_executed_keyword_queries"] = (
                "The following keyword queries were not re-run as they were "
                "already executed and won't return new results: "
                + ", ".join(already_executed_keyword)
            )
        if already_executed_vector:
            out["already_executed_vector_queries"] = (
                "The following vector queries were not re-run as they were "
                "already executed and won't return new results: "
                + ", ".join(already_executed_vector)
            )
        return out

    def inspect_materials(self, material_names: list[str]) -> list[dict[str, Any]]:
        logger.info("Inspecting materials: %s", material_names)
        rows: list[dict[str, Any]] = []
        for name in material_names:
            for material in self.material_library.get_materials_by_reference_product_name(
                name
            ):
                rows.append(
                    {
                        "reference_product_name": material.reference_product_name,
                        "product_information": material.product_information,
                    }
                )
        found = {row["reference_product_name"] for row in rows}
        self._log_call(
            "inspect_ecoinvent",
            {
                "material_names": list(material_names),
                "found": [n for n in material_names if n in found],
                "missing": [n for n in material_names if n not in found],
            },
        )
        return rows
