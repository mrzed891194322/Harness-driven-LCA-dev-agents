#!/usr/bin/env python3
"""Build Gemini embeddings for the vendored ecoinvent picklist (do not run in CI).

Outputs under .cache/benchmark/pcfbench/ecoinvent/:
  embeddings_gemini.npy
  embeddings_gemini_uuids.json
  embedding_model_gemini.txt

Requires API key in PCFB_ECOINVENT_KEYFILE (or default ~/.config/.../pcfbench-ecoinvent-gemini.key).
Uses Gemini REST gemini-embedding-001, output_dimensionality=768, L2-normalised rows.
Text per row: activity_name + " " + product_information (see upstream embed_gemini.py).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.tools.shared.pcfbench_ecoinvent.embed import embed_text  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.npy import write_float32_2d  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.paths import (  # noqa: E402
    default_embeddings_dir,
    default_keyfile,
    default_picklist_path,
)

GEMINI_MODEL = "gemini-embedding-001"


def _embed_with_retry(text: str, *, keyfile: Path) -> list[float]:
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            return embed_text(text, keyfile=keyfile)
        except Exception as exc:
            last_err = exc
            if attempt == 2:
                raise
            time.sleep(2**attempt)
    raise RuntimeError("unreachable") from last_err


def main() -> int:
    picklist = default_picklist_path(REPO)
    out_dir = default_embeddings_dir(REPO)
    out_dir.mkdir(parents=True, exist_ok=True)
    npy = out_dir / "embeddings_gemini.npy"
    uuids_json = out_dir / "embeddings_gemini_uuids.json"
    model_txt = out_dir / "embedding_model_gemini.txt"
    keyfile = default_keyfile()

    with picklist.open(encoding="utf-8") as f:
        materials = [json.loads(line) for line in f if line.strip()]
    texts: list[str] = []
    uuids: list[str] = []
    for material in materials:
        activity_name = material["activity_name"]
        product_information = material.get("product_information", "") or ""
        texts.append(f"{activity_name} {product_information}".strip())
        uuids.append(material["activity_uuid_product_uuid"])

    vectors: list[list[float]] = []
    for i, text in enumerate(texts):
        vec = _embed_with_retry(text, keyfile=keyfile)
        vectors.append(vec)
        if (i + 1) % 50 == 0:
            print(f"Embedded {i + 1}/{len(texts)}", flush=True)

    write_float32_2d(npy, vectors)
    uuids_json.write_text(json.dumps(uuids, indent=2) + "\n", encoding="utf-8")
    model_txt.write_text(GEMINI_MODEL + "\n", encoding="utf-8")
    print(f"Wrote {npy} rows={len(vectors)} cols={len(vectors[0])} and sidecar {uuids_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
