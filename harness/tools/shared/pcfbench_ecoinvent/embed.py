"""Live query embedding (Gemini REST); mockable for offline tests."""

from __future__ import annotations

import json
import math
import random
import ssl
import time
import urllib.error
import urllib.request
from http.client import RemoteDisconnected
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
_BATCH_EMBED_URL = (
    "https://generativelanguage.googleapis.com/v1beta/"
    f"models/{_GEMINI_MODEL}:batchEmbedContents"
)
_REQUEST_TIMEOUT_S = 120.0
_EMBED_NORMALIZE_FLAG = "l2"

_DEFAULT_MAX_RETRIES = 6
_DEFAULT_RETRY_BASE_S = 2.0
_DEFAULT_RETRY_CAP_S = 60.0

# Optional test hook: set to a callable(text) -> sequence of floats
_OVERRIDE: Callable[[str], Sequence[float]] | None = None
_BATCH_OVERRIDE: Callable[[list[str]], Sequence[Sequence[float]]] | None = None

_KEY_CACHE: tuple[Path, str] | None = None

# Test-only: replace to stub time.sleep in retry loops
_sleep_fn: Callable[[float], None] = time.sleep
_retry_rng: random.Random = random.Random()


def set_encode_override(fn: Callable[[str], Sequence[float]] | None) -> None:
    global _OVERRIDE  # noqa: PLW0603
    _OVERRIDE = fn


def set_batch_embed_override(
    fn: Callable[[list[str]], Sequence[Sequence[float]]] | None,
) -> None:
    global _BATCH_OVERRIDE  # noqa: PLW0603
    _BATCH_OVERRIDE = fn


def reset_embed_test_state() -> None:
    """Clear API key cache and restore default sleep/rng (for offline tests)."""
    global _KEY_CACHE, _sleep_fn, _retry_rng  # noqa: PLW0603
    _KEY_CACHE = None
    _sleep_fn = time.sleep
    _retry_rng = random.Random()


def set_embed_sleep_for_tests(fn: Callable[[float], None] | None) -> None:
    global _sleep_fn  # noqa: PLW0603
    _sleep_fn = fn or time.sleep


def set_embed_retry_rng_for_tests(rng: random.Random | None) -> None:
    global _retry_rng  # noqa: PLW0603
    _retry_rng = rng or random.Random()


def _read_api_key(keyfile: Path | None = None) -> str:
    global _KEY_CACHE  # noqa: PLW0603
    path = keyfile or default_keyfile()
    if _KEY_CACHE is not None and _KEY_CACHE[0] == path:
        return _KEY_CACHE[1]
    if not path.is_file():
        raise RuntimeError(
            f"Gemini API key file missing at {path}. "
            "Set PCFB_ECOINVENT_KEYFILE to a file containing the key (one line). "
            "Required for vector_queries; keyword-only search still works without it."
        )
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError(f"Gemini API key file is empty: {path}")
    _KEY_CACHE = (path, text)
    return text


def clean_embed_text(text: str) -> str:
    return text.replace("\n", " ")


def embed_entry_key(text: str) -> str:
    """Stable cache key for a picklist embedding row (model|dim|normalize|text)."""
    import hashlib

    payload = (
        f"{_GEMINI_MODEL}|{_OUTPUT_DIM}|{_EMBED_NORMALIZE_FLAG}|{clean_embed_text(text)}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _l2_normalize(vec: Sequence[float]) -> list[float]:
    out = [float(x) for x in vec]
    norm = math.sqrt(sum(x * x for x in out))
    if norm > 0:
        out = [x / norm for x in out]
    return out


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    detail = exc.read().decode("utf-8", errors="replace")
    if len(detail) > 200:
        detail = detail[:200] + "..."
    return detail or exc.reason or ""


def _is_retryable_http(code: int) -> bool:
    return code == 429 or 500 <= code <= 599


def _is_non_retryable_http(code: int) -> bool:
    return code in (400, 401, 403, 404)


def _retry_after_seconds(exc: urllib.error.HTTPError) -> float | None:
    raw = exc.headers.get("Retry-After") if exc.headers else None
    if not raw:
        return None
    raw = raw.strip()
    if raw.isdigit():
        return float(raw)
    return None


def _is_retryable_transport(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, ssl.SSLEOFError):
            return True
        if isinstance(reason, ConnectionResetError):
            return True
        if isinstance(reason, RemoteDisconnected):
            return True
        if isinstance(reason, OSError):
            return True
        return True
    if isinstance(exc, ssl.SSLEOFError):
        return True
    if isinstance(exc, ConnectionResetError):
        return True
    if isinstance(exc, RemoteDisconnected):
        return True
    return False


def _backoff_seconds(attempt: int) -> float:
    delay = min(
        _DEFAULT_RETRY_CAP_S,
        _DEFAULT_RETRY_BASE_S * (2**attempt),
    )
    jitter = _retry_rng.uniform(0, delay * 0.25)
    return delay + jitter


def _raise_batch_http(exc: urllib.error.HTTPError) -> None:
    detail = _http_error_detail(exc)
    raise RuntimeError(
        f"Gemini batch embed HTTP {exc.code}: {detail or exc.reason}"
    ) from exc


def _batch_request_body(texts: list[str]) -> bytes:
    requests: list[dict[str, Any]] = []
    for text in texts:
        requests.append(
            {
                "model": _GEMINI_MODEL_RESOURCE,
                "content": {"parts": [{"text": clean_embed_text(text)}]},
                "outputDimensionality": _OUTPUT_DIM,
            }
        )
    return json.dumps({"requests": requests}).encode("utf-8")


def _parse_batch_response(
    payload: dict[str, Any], *, expected: int
) -> list[list[float]]:
    embeddings = payload.get("embeddings")
    if not isinstance(embeddings, list):
        raise RuntimeError("Gemini batch returned no embeddings list")
    if len(embeddings) != expected:
        raise RuntimeError(
            f"Gemini batch count mismatch: got {len(embeddings)}, expected {expected}"
        )
    out: list[list[float]] = []
    for i, item in enumerate(embeddings):
        values = item.get("values") if isinstance(item, dict) else None
        if not values:
            raise RuntimeError(f"Gemini batch row {i} has empty embedding")
        if len(values) != _OUTPUT_DIM:
            raise RuntimeError(
                f"Gemini batch row {i} dim {len(values)} != {_OUTPUT_DIM}"
            )
        out.append(_l2_normalize(values))
    return out


def _batch_embed_via_rest_once(texts: list[str], *, keyfile: Path) -> list[list[float]]:
    api_key = _read_api_key(keyfile)
    body = _batch_request_body(texts)
    req = urllib.request.Request(
        _BATCH_EMBED_URL,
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
    except urllib.error.HTTPError:
        raise
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gemini batch embed request failed: {exc.reason}") from exc

    try:
        return _parse_batch_response(payload, expected=len(texts))
    except RuntimeError:
        raise


def embed_texts_batch(
    texts: list[str],
    *,
    keyfile: Path | None = None,
    max_retries: int = _DEFAULT_MAX_RETRIES,
) -> list[list[float]]:
    """Embed many texts in one batchEmbedContents call (with retries)."""
    if not texts:
        return []
    if _BATCH_OVERRIDE is not None:
        rows = _BATCH_OVERRIDE(texts)
        return [_l2_normalize(r) for r in rows]
    if _OVERRIDE is not None:
        return [_l2_normalize(_OVERRIDE(t)) for t in texts]
    path = keyfile or default_keyfile()

    last_err: BaseException | None = None
    for attempt in range(max_retries):
        try:
            return _batch_embed_via_rest_once(texts, keyfile=path)
        except urllib.error.HTTPError as exc:
            if _is_non_retryable_http(exc.code):
                _raise_batch_http(exc)
            if not _is_retryable_http(exc.code) and 400 <= exc.code < 500:
                _raise_batch_http(exc)
            last_err = exc
            if attempt + 1 >= max_retries:
                _raise_batch_http(exc)
            wait = _retry_after_seconds(exc) if exc.code == 429 else None
            _sleep_fn(wait if wait is not None else _backoff_seconds(attempt))
        except RuntimeError as exc:
            last_err = exc
            msg = str(exc)
            if msg.startswith("Gemini batch embed request failed"):
                if attempt + 1 >= max_retries:
                    raise
                _sleep_fn(_backoff_seconds(attempt))
                continue
            if attempt + 1 >= max_retries:
                raise
            _sleep_fn(_backoff_seconds(attempt))
        except BaseException as exc:
            if not _is_retryable_transport(exc):
                raise
            last_err = exc
            if attempt + 1 >= max_retries:
                if isinstance(exc, urllib.error.URLError):
                    raise RuntimeError(
                        f"Gemini batch embed request failed: {exc.reason}"
                    ) from exc
                raise
            _sleep_fn(_backoff_seconds(attempt))

    raise RuntimeError("Gemini batch embed failed") from last_err


def _embed_via_rest(text: str, *, keyfile: Path) -> list[float]:
    api_key = _read_api_key(keyfile)
    cleaned = clean_embed_text(text)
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
        detail = _http_error_detail(exc)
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


def gemini_batch_embed_request_target() -> str:
    """Public for tests asserting batch REST endpoint shape."""
    return _BATCH_EMBED_URL


def gemini_output_dimension() -> int:
    return _OUTPUT_DIM


def gemini_model_name() -> str:
    return _GEMINI_MODEL