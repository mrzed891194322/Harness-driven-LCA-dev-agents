#!/usr/bin/env python3
"""Build Gemini embeddings for the vendored ecoinvent picklist (do not run in CI).

Outputs under .cache/benchmark/pcfbench/ecoinvent/:
  embeddings_gemini.npy
  embeddings_gemini_uuids.json
  embedding_model_gemini.txt

Requires API key in PCFB_ECOINVENT_KEYFILE (or default ~/.config/.../pcfbench-ecoinvent-gemini.key).
Uses Gemini REST gemini-embedding-001 batchEmbedContents, output_dimensionality=768, L2-normalised rows.
Text per row: activity_name + " " + product_information (see upstream embed_gemini.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.tools.shared.pcfbench_ecoinvent.picklist_embed_build import (  # noqa: E402
    main as run_main,
)

if __name__ == "__main__":
    raise SystemExit(run_main())
else:

    def main() -> int:
        return run_main()