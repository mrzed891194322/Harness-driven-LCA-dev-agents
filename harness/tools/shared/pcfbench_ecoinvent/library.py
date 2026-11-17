"""In-memory picklist library: keyword + vector search."""

from __future__ import annotations

import json
import re
from pathlib import Path

from harness.tools.shared.pcfbench_ecoinvent.embed import encode_query
from harness.tools.shared.pcfbench_ecoinvent.models import PicklistMaterial
from harness.tools.shared.pcfbench_ecoinvent.npy import read_float32_2d

# Shared by every caller of keyword search, including a direct library call.
# The 01 nodes do not mount this MCP; this round only evaluates 04.
DEFAULT_KEYWORD_LIMIT = 25

_WASTE_RE = re.compile(r"(?<![a-z])(?:waste|wastes)(?![a-z])|废物|废料", re.IGNORECASE)
_VIRGIN_RE = re.compile(r"(?<![a-z])(?:virgin|primary)(?![a-z])|原生", re.IGNORECASE)
_RECYCLED_RE = re.compile(r"(?<![a-z])(?:recycled|secondary)(?![a-z])|再生", re.IGNORECASE)
_INTENT_RES = (
    ("waste", _WASTE_RE),
    ("virgin", _VIRGIN_RE),
    ("recycled", _RECYCLED_RE),
)


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _intent_flags(text: str) -> frozenset[str]:
    return frozenset(name for name, pattern in _INTENT_RES if pattern.search(text))


def _keyword_core(query: str) -> tuple[frozenset[str], str]:
    intent = _intent_flags(query)
    core = query
    for _, pattern in _INTENT_RES:
        core = pattern.sub(" ", core)
    return intent, " ".join(core.split()).lower()


def _top_k_indices(scores: list[float], k: int) -> list[int]:
    """Descending score; equal scores keep lower row index first (stable)."""
    n = len(scores)
    if k >= n:
        return sorted(range(n), key=lambda i: (-scores[i], i))
    ranked = sorted(enumerate(scores), key=lambda item: (-item[1], item[0]))
    return [i for i, _ in ranked[:k]]


class MaterialLibrary:
    __slots__ = ("_by_id", "_materials_in_order", "_embeddings", "_ids_in_order")

    def __init__(
        self,
        *,
        materials: list[PicklistMaterial],
        embeddings: list[list[float]] | None,
        ids_in_order: list[str],
    ) -> None:
        if embeddings is not None and len(embeddings) != len(ids_in_order):
            raise ValueError(
                "embeddings rows must match ids_in_order length: "
                f"{len(embeddings)} vs {len(ids_in_order)}"
            )
        self._by_id = {m.activity_uuid_product_uuid: m for m in materials}
        self._materials_in_order = materials
        self._embeddings = embeddings
        self._ids_in_order = ids_in_order

    @classmethod
    def load(
        cls,
        picklist_path: Path,
        embeddings_dir: Path,
    ) -> "MaterialLibrary":
        with picklist_path.open(encoding="utf-8") as f:
            raw_materials = [json.loads(line) for line in f if line.strip()]
        materials = [
            PicklistMaterial(
                activity_uuid_product_uuid=str(row["activity_uuid_product_uuid"]),
                activity_name=str(row.get("activity_name") or ""),
                reference_product_name=str(row["reference_product_name"]),
                product_information=str(row.get("product_information") or ""),
            )
            for row in raw_materials
        ]
        picklist_uuids = [m.activity_uuid_product_uuid for m in materials]

        npy = embeddings_dir / "embeddings_gemini.npy"
        uuids_path = embeddings_dir / "embeddings_gemini_uuids.json"
        if not npy.is_file():
            return cls(materials=materials, embeddings=None, ids_in_order=picklist_uuids)

        embeddings = read_float32_2d(npy)
        if not uuids_path.is_file():
            raise FileNotFoundError(
                f"Embedding row-order UUID sidecar not found at {uuids_path}."
            )
        sidecar_uuids = json.loads(uuids_path.read_text(encoding="utf-8"))
        if sidecar_uuids != picklist_uuids:
            raise RuntimeError(
                "Picklist row order does not match the embedding sidecar: "
                f"{len(picklist_uuids)} vs {len(sidecar_uuids)} rows."
            )
        return cls(materials=materials, embeddings=embeddings, ids_in_order=picklist_uuids)

    @classmethod
    def load_picklist(cls, picklist_path: Path) -> MaterialLibrary:
        """Rows only. Does not open the embedding cache or the vector key."""
        with picklist_path.open(encoding="utf-8") as handle:
            raw_materials = [json.loads(line) for line in handle if line.strip()]
        materials = [
            PicklistMaterial(
                activity_uuid_product_uuid=str(row["activity_uuid_product_uuid"]),
                activity_name=str(row.get("activity_name") or ""),
                reference_product_name=str(row["reference_product_name"]),
                product_information=str(row.get("product_information") or ""),
            )
            for row in raw_materials
        ]
        return cls(
            materials=materials,
            embeddings=None,
            ids_in_order=[item.activity_uuid_product_uuid for item in materials],
        )

    def get_materials_by_reference_product_name(self, name: str) -> list[PicklistMaterial]:
        return [m for m in self._materials_in_order if m.reference_product_name == name]

    def search_keyword(
        self, query: str, *, max_results: int = DEFAULT_KEYWORD_LIMIT
    ) -> list[PicklistMaterial]:
        """Name substring, then product_information if name hits are short of the cap.

        Omitting ``max_results`` and passing 25 are the same. Waste, virgin, and
        recycled intent only reorders. A recycled row is not dropped or given a
        negative score when the query does not ask for virgin. Vector auth is
        not used.
        """
        if max_results <= 0:
            return []
        intent, core = _keyword_core(query)
        if not core and not intent:
            return []
        name_hits: list[tuple[int, int, PicklistMaterial]] = []
        info_hits: list[tuple[int, int, PicklistMaterial]] = []
        for index, material in enumerate(self._materials_in_order):
            row_text = "\n".join(
                (
                    material.reference_product_name,
                    material.activity_name,
                    material.product_information,
                )
            )
            bonus = len(intent & _intent_flags(row_text))
            name = material.reference_product_name.lower()
            info = material.product_information.lower()
            if core:
                name_hit = core in name
                info_hit = core in info
            else:
                name_hit = bool(intent & _intent_flags(material.reference_product_name))
                info_hit = bool(intent & _intent_flags(material.product_information))
            if name_hit:
                name_hits.append((bonus, index, material))
            elif info_hit:
                info_hits.append((bonus, index, material))
        name_hits.sort(key=lambda item: (-item[0], item[1]))
        info_hits.sort(key=lambda item: (-item[0], item[1]))
        chosen: list[PicklistMaterial] = []
        seen: set[str] = set()

        def _take(rows: list[tuple[int, int, PicklistMaterial]]) -> None:
            for _bonus, _index, material in rows:
                uid = material.activity_uuid_product_uuid
                if uid in seen:
                    continue
                seen.add(uid)
                chosen.append(material)
                if len(chosen) >= max_results:
                    return

        _take(name_hits)
        if len(chosen) < max_results:
            _take(info_hits)
        return chosen

    def search_vector(
        self,
        query: str,
        *,
        k: int = 10,
        keyfile: Path | None = None,
    ) -> list[PicklistMaterial]:
        if self._embeddings is None:
            raise RuntimeError(
                "Vector search needs precomputed picklist embeddings; "
                "build with .benchmark/scripts/build_ecoinvent_picklist_embeddings.py"
            )
        query_vec = encode_query(query, keyfile=keyfile)
        scores = [_dot(row, query_vec) for row in self._embeddings]
        order = _top_k_indices(scores, k)
        out: list[PicklistMaterial] = []
        for idx in order:
            mid = self._ids_in_order[idx]
            material = self._by_id.get(mid)
            if material is not None:
                out.append(material)
        return out

    def search_combined(
        self,
        *,
        keyword_queries: list[str],
        vector_queries: list[str],
        max_keyword_search_results: int = DEFAULT_KEYWORD_LIMIT,
        max_vector_search_results: int = 10,
        vector_encoder: object | None = None,
        keyfile: Path | None = None,
    ) -> list[PicklistMaterial]:
        unique: dict[str, PicklistMaterial] = {}
        for query in keyword_queries:
            for material in self.search_keyword(
                query, max_results=max_keyword_search_results
            ):
                unique.setdefault(material.activity_uuid_product_uuid, material)
        for query in vector_queries:
            if vector_encoder is not None:
                for material in vector_encoder(self, query, k=max_vector_search_results):
                    unique.setdefault(material.activity_uuid_product_uuid, material)
            else:
                for material in self.search_vector(
                    query, k=max_vector_search_results, keyfile=keyfile
                ):
                    unique.setdefault(material.activity_uuid_product_uuid, material)
        return list(unique.values())
