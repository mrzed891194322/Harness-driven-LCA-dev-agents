"""Live query embedding (Gemini REST); mockable for offline tests."""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.tools.shared.pcfbench_ecoinvent.paths import default_keyfile

_GEMINI_MODEL = "gemini-embedding-001"
_GEMINI_MODEL_RESOURCE = f"models/{_GEMINI_MODEL}"
_OUTPUT_DIM = 768
_EMBED_URL = (
    "https://generativelanguage.googleapis.com/v1beta/"
    f"models/{_GEMINI_MODEL}:embedContent"
)
_REQUEST_TIMEOUT_S = 120.0

# Optional test hook: set to a callable(text) -> sequence of floats
_OVERRIDE: Callable[[str], Sequence[float]] | None = None


def set_encode_override(fn: Callable[[str], Sequence[float]] | None) -> None:
    global _OVERRIDE  # noqa: PLW0603
    _OVERRIDE = fn


def _read_api_key(keyfile: Path | None = None) -> str:
    path = keyfile or default_keyfile()
    if not path.is_file():
        raise RuntimeError(
            f"Gemini API key file missing at {path}. "
            "Set PCFB_ECOINVENT_KEYFILE to a file containing the key (one line). "
            "Required for vector_queries; keyword-only search still works without it."
        )
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError(f"Gemini API key file is empty: {path}")
    return text


def _l2_normalize(vec: Sequence[float]) -> list[float]:
    out = [float(x) for x in vec]
    norm = math.sqrt(sum(x * x for x in out))
    if norm > 0:
        out = [x / norm for x in out]
    return out


def _embed_via_rest(text: str, *, keyfile: Path) -> list[float]:
    api_key = _read_api_key(keyfile)
    cleaned = text.replace("\n", " ")
    body = json.dumps(
        {
            "model": _GEMINI_MODEL_RESOURCE,
            "content": {"parts": [{"text": cleaned}]},
            "outputDimensionality": _OUTPUT_DIM,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        _EMBED_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT_S) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if len(detail) > 200:
            detail = detail[:200] + "..."
        raise RuntimeError(
            f"Gemini embed HTTP {exc.code}: {detail or exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gemini embed request failed: {exc.reason}") from exc

    embedding = payload.get("embedding") or {}
    values = embedding.get("values")
    if not values:
        raise RuntimeError("Gemini returned an empty embedding")
    return _l2_normalize(values)


def encode_query(text: str, *, keyfile: Path | None = None) -> list[float]:
    if _OVERRIDE is not None:
        return _l2_normalize(_OVERRIDE(text))
    path = keyfile or default_keyfile()
    return _embed_via_rest(text, keyfile=path)


def embed_text(text: str, *, keyfile: Path | None = None) -> list[float]:
    """Embed arbitrary text (build script); same API and normalization as queries."""
    if _OVERRIDE is not None:
        return _l2_normalize(_OVERRIDE(text))
    path = keyfile or default_keyfile()
    return _embed_via_rest(text, keyfile=path)


def vector_requires_credentials(vector_queries: list[str]) -> bool:
    return bool(vector_queries)


def gemini_embed_request_target() -> str:
    """Public for tests asserting REST endpoint shape."""
    return _EMBED_URL
