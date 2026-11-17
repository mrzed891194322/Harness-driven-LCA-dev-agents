"""Per-case search tracker with optional JSON persistence."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from harness.tools.shared.pcfbench_ecoinvent.embed import vector_requires_credentials
from harness.tools.shared.pcfbench_ecoinvent.paths import default_keyfile
from harness.tools.shared.pcfbench_ecoinvent.library import (
    DEFAULT_KEYWORD_LIMIT,
    MaterialLibrary,
)

logger = logging.getLogger(__name__)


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

        search_results = self.material_library.search_combined(
            keyword_queries=new_keyword_queries,
            vector_queries=new_vector_queries,
            max_keyword_search_results=max_keyword_search_results,
            max_vector_search_results=max_vector_search_results,
            keyfile=self._keyfile,
        )

        novel_results = [
            m
            for m in search_results
            if m.activity_uuid_product_uuid not in self._returned_material_ids
        ]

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
        return rows
