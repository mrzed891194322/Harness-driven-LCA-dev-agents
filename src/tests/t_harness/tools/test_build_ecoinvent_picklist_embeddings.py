"""Offline tests for batched picklist embedding build (no network)."""

from __future__ import annotations

import json
import math
import ssl
import sys
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO))

from harness.tools.shared.pcfbench_ecoinvent.embed import (  # noqa: E402
    embed_texts_batch,
    gemini_batch_embed_request_target,
    reset_embed_test_state,
    set_batch_embed_override,
    set_embed_retry_rng_for_tests,
    set_embed_sleep_for_tests,
    set_encode_override,
)
from harness.tools.shared.pcfbench_ecoinvent.library import MaterialLibrary  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.npy import read_float32_2d  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.picklist_embed_build import (  # noqa: E402
    clamp_batch_size,
    load_partial_state,
    run_build,
)

_DIM = 768


@pytest.fixture(autouse=True)
def _reset_embed_hooks() -> None:
    reset_embed_test_state()
    set_encode_override(None)
    set_batch_embed_override(None)
    yield
    reset_embed_test_state()
    set_encode_override(None)
    set_batch_embed_override(None)


@pytest.fixture
def mini_picklist(tmp_path: Path) -> Path:
    rows = [
        {
            "activity_uuid_product_uuid": "u1",
            "activity_name": "act one",
            "reference_product_name": "prod one",
            "product_information": "alpha",
        },
        {
            "activity_uuid_product_uuid": "u2",
            "activity_name": "act two",
            "reference_product_name": "prod two",
            "product_information": "beta",
        },
        {
            "activity_uuid_product_uuid": "u3",
            "activity_name": "act three",
            "reference_product_name": "prod three",
            "product_information": "gamma",
        },
        {
            "activity_uuid_product_uuid": "u4",
            "activity_name": "act four",
            "reference_product_name": "prod four",
            "product_information": "delta",
        },
    ]
    path = tmp_path / "pick.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def _fake_vec(seed: str, *, raw_scale: float = 1.0) -> list[float]:
    out = [0.0] * _DIM
    h = sum(ord(c) for c in seed)
    out[h % _DIM] = raw_scale
    out[(h + 3) % _DIM] = raw_scale * 0.5
    return out


def _unit(vec: list[float]) -> float:
    return math.sqrt(sum(x * x for x in vec))


def test_clamp_batch_size() -> None:
    assert clamp_batch_size(200) == 100
    assert clamp_batch_size(0) == 1
    assert clamp_batch_size(50) == 50


def test_batch_override_order_and_l2_normalize() -> None:
    def batch(texts: list[str]) -> list[list[float]]:
        return [_fake_vec(t, raw_scale=3.0) for t in texts]

    set_batch_embed_override(batch)
    got = embed_texts_batch(["a", "b"])
    assert len(got) == 2
    for vec in got:
        assert len(vec) == _DIM
        assert _unit(vec) == pytest.approx(1.0, rel=1e-5)


def test_batch_rest_shape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("offline-test-key\n", encoding="utf-8")
    captured: dict = {}

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode("utf-8"))
        captured["body"] = body
        embs = []
        for sub in body["requests"]:
            embs.append({"values": [1.0] + [0.0] * (_DIM - 1)})
        resp = MagicMock()
        resp.read.return_value = json.dumps({"embeddings": embs}).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    vecs = embed_texts_batch(["line\none", "two"], keyfile=keyfile)
    assert captured["url"] == gemini_batch_embed_request_target()
    assert "offline-test-key" not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "offline-test-key"
    assert captured["body"]["requests"][0]["content"]["parts"][0]["text"] == "line one"
    assert len(vecs) == 2
    assert len(vecs[0]) == _DIM


def test_retry_ssl_then_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    calls = {"n": 0}
    slept: list[float] = []
    set_embed_sleep_for_tests(lambda s: slept.append(s))
    set_embed_retry_rng_for_tests(__import__("random").Random(0))

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.URLError(ssl.SSLEOFError("eof"))
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"embeddings": [{"values": [2.0, 0.0] + [0.0] * (_DIM - 2)}]}
        ).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    vec = embed_texts_batch(["x"], keyfile=keyfile)[0]
    assert calls["n"] == 2
    assert slept
    assert _unit(vec) == pytest.approx(1.0, rel=1e-5)


def test_retry_429_respects_retry_after(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    calls = {"n": 0}
    slept: list[float] = []
    set_embed_sleep_for_tests(lambda s: slept.append(s))

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        calls["n"] += 1
        if calls["n"] == 1:
            exc = urllib.error.HTTPError(
                req.full_url,
                429,
                "rate",
                hdrs={"Retry-After": "7"},
                fp=BytesIO(b"{}"),
            )
            raise exc
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"embeddings": [{"values": [1.0] + [0.0] * (_DIM - 1)}]}
        ).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    embed_texts_batch(["x"], keyfile=keyfile)
    assert calls["n"] == 2
    assert slept == [7.0]


def test_retry_503_then_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    calls = {"n": 0}
    slept: list[float] = []
    set_embed_sleep_for_tests(lambda s: slept.append(s))
    set_embed_retry_rng_for_tests(__import__("random").Random(1))

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(
                req.full_url, 503, "unavailable", hdrs={}, fp=BytesIO(b"{}")
            )
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"embeddings": [{"values": [1.0] + [0.0] * (_DIM - 1)}]}
        ).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    embed_texts_batch(["x"], keyfile=keyfile)
    assert calls["n"] == 2
    assert slept


def test_http_400_no_retry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    calls = {"n": 0}
    slept: list[float] = []
    set_embed_sleep_for_tests(lambda s: slept.append(s))

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        calls["n"] += 1
        raise urllib.error.HTTPError(
            req.full_url, 400, "bad", hdrs={}, fp=BytesIO(b"{}")
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match="HTTP 400"):
        embed_texts_batch(["x"], keyfile=keyfile)
    assert calls["n"] == 1
    assert slept == []


@pytest.mark.parametrize("code", [401, 403])
def test_http_4xx_no_retry(
    code: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    calls = {"n": 0}
    set_embed_sleep_for_tests(lambda s: None)

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        calls["n"] += 1
        raise urllib.error.HTTPError(
            req.full_url, code, "nope", hdrs={}, fp=BytesIO(b"{}")
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=f"HTTP {code}"):
        embed_texts_batch(["x"], keyfile=keyfile)
    assert calls["n"] == 1


def test_partial_metadata_mismatch_not_reused(
    tmp_path: Path, mini_picklist: Path
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    partial = out / "embeddings_gemini.partial.jsonl"
    partial.write_text(
        json.dumps(
            {
                "_meta": True,
                "model": "wrong-model",
                "dim": _DIM,
                "normalize": "l2",
                "picklist_sha256": "00",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rc = run_build(
        repo=REPO,
        picklist=mini_picklist,
        out_dir=out,
        keyfile=tmp_path / "k",
        dry_run=True,
    )
    assert rc == 2


def test_resume_skips_completed_batches(
    tmp_path: Path, mini_picklist: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("secret\n", encoding="utf-8")
    out = tmp_path / "out"
    seen_batches: list[tuple[str, ...]] = []
    fail_once = {"armed": True}

    def batch_fn(texts: list[str]) -> list[list[float]]:
        seen_batches.append(tuple(texts))
        if fail_once["armed"] and len(seen_batches) == 2:
            fail_once["armed"] = False
            raise RuntimeError("simulated batch failure after partial persist")
        return [_fake_vec(t) for t in texts]

    set_batch_embed_override(batch_fn)
    rc1 = run_build(
        repo=REPO,
        picklist=mini_picklist,
        out_dir=out,
        keyfile=keyfile,
        batch_size=2,
        concurrency=1,
    )
    assert rc1 == 1
    assert seen_batches[0] == ("act one alpha", "act two beta")

    seen_batches.clear()
    set_batch_embed_override(batch_fn)
    rc2 = run_build(
        repo=REPO,
        picklist=mini_picklist,
        out_dir=out,
        keyfile=keyfile,
        batch_size=2,
        concurrency=1,
    )
    assert rc2 == 0
    assert seen_batches == [("act three gamma", "act four delta")]
    assert "act one alpha" not in {t for batch in seen_batches for t in batch}


def test_full_build_material_library_vector_search(
    tmp_path: Path, mini_picklist: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    out = tmp_path / "out"

    set_batch_embed_override(lambda texts: [_fake_vec(t) for t in texts])
    assert (
        run_build(
            repo=REPO,
            picklist=mini_picklist,
            out_dir=out,
            keyfile=keyfile,
            batch_size=2,
            concurrency=2,
        )
        == 0
    )
    npy = read_float32_2d(out / "embeddings_gemini.npy")
    assert len(npy) == 4
    assert len(npy[0]) == _DIM
    lib = MaterialLibrary.load(mini_picklist, out)
    set_encode_override(lambda q: _fake_vec(q))
    hits = lib.search_vector("act two beta", k=1)
    assert hits[0].activity_uuid_product_uuid == "u2"


def test_load_partial_ignores_truncated_last_line(tmp_path: Path, mini_picklist: Path) -> None:
    from harness.tools.shared.pcfbench_ecoinvent.picklist_embed_build import (
        picklist_file_sha256,
    )

    sha = picklist_file_sha256(mini_picklist)
    meta = {
        "_meta": True,
        "model": "gemini-embedding-001",
        "dim": _DIM,
        "normalize": "l2",
        "picklist_sha256": sha,
    }
    partial = tmp_path / "p.jsonl"
    partial.write_text(
        json.dumps(meta) + "\n" + '{"key":"abc","vector":[' + "\n",
        encoding="utf-8",
    )
    loaded = load_partial_state(partial, expected_meta=meta)
    assert loaded == {}


def test_limit_skips_final_npy(tmp_path: Path, mini_picklist: Path) -> None:
    keyfile = tmp_path / "k"
    keyfile.write_text("k\n", encoding="utf-8")
    out = tmp_path / "out"
    set_batch_embed_override(lambda texts: [_fake_vec(t) for t in texts])
    assert (
        run_build(
            repo=REPO,
            picklist=mini_picklist,
            out_dir=out,
            keyfile=keyfile,
            batch_size=10,
            limit=2,
        )
        == 0
    )
    assert not (out / "embeddings_gemini.npy").is_file()
    assert (out / "embeddings_gemini.partial.jsonl").is_file()