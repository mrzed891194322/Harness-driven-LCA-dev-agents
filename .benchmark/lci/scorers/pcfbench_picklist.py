"""Vendored ecoinvent reference product names (PCFBench picklist)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PICKLIST = REPO / ".benchmark" / "lci" / "pcfbench_official" / "ecoinvent_picklist.jsonl"


@lru_cache(maxsize=1)
def load_reference_product_names() -> frozenset[str]:
    if not PICKLIST.is_file():
        raise FileNotFoundError(f"Missing ecoinvent picklist: {PICKLIST}")
    names: set[str] = set()
    for line in PICKLIST.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        name = str(obj.get("reference_product_name") or "").strip()
        if name:
            names.add(" ".join(name.casefold().split()))
    if not names:
        raise ValueError(f"Empty picklist: {PICKLIST}")
    return frozenset(names)
