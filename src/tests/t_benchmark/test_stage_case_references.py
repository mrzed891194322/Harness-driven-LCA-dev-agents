"""Regression tests for run_batch.stage_case_references (mocked API)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / ".benchmark" / "scripts"))

import run_batch  # noqa: E402


def _case_root(tmp_path: Path, case_id: str = "case-a") -> dict[str, Any]:
    d = tmp_path / case_id
    (d / "input").mkdir(parents=True)
    return {"dir": d, "case_id": case_id}


@pytest.fixture
def staged_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], list[str], list[bytes]]]:
    calls: list[tuple[list[str], list[str], list[bytes]]] = []

    monkeypatch.setattr(run_batch, "clear_references", lambda api, tee: None)

    def _fake_multipart(
        api: str,
        path: str,
        files: list[tuple[str, bytes]],
        *,
        paths: list[str] | None = None,
        types: list[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        names = paths if paths is not None else [n for n, _ in files]
        tys = types or []
        payloads = [blob for _, blob in files]
        calls.append((names, tys, payloads))
        return {"status": "ok", "saved": [{"name": n} for n in names]}

    monkeypatch.setattr(run_batch, "api_multipart", _fake_multipart)
    return calls


def test_extract_reference_only(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "reference.md").write_text("document text", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="bom-extract-03")
    names, types, _ = staged_calls[0]
    assert names == ["reference.md"]
    assert types == ["knowledge"]


def test_synthetic_bom_files_with_reference(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "bom.json").write_text("{}", encoding="utf-8")
    (inp / "reference.md").write_text("md", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="bom-claims-01")
    names, types, _ = staged_calls[0]
    assert names == ["bom.json"]
    assert types == ["bom"]


def test_clear_references_delete_failure_blocks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "reference.md").write_text("sample", encoding="utf-8")
    (inp / "query.md").write_text("plan", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and path == "/api/references":
            return {"files": [{"name": "options.json", "type": "knowledge"}]}
        if method == "DELETE":
            raise RuntimeError("HTTP 500 delete failed")
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    multipart_called = False

    def _multipart(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal multipart_called
        multipart_called = True
        return {}

    monkeypatch.setattr(run_batch, "api_multipart", _multipart)
    with pytest.raises(RuntimeError, match="delete failed"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="bom-extract-03")
    assert not multipart_called


def test_run_one_clear_failure_never_calls_workflow_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_dir = tmp_path / "c1"
    (case_dir / "input").mkdir(parents=True)
    q = case_dir / "input" / "query.md"
    q.write_text("plan text", encoding="utf-8")
    case = {
        "id": "c1",
        "dir": case_dir,
        "query": q,
    }
    tee = run_batch.Tee(tmp_path / "tee.log")
    start_hits: list[str] = []

    def _stage(*_a: Any, **_k: Any) -> list[str]:
        raise RuntimeError("references not empty after clear")

    monkeypatch.setattr(run_batch, "wait_idle", lambda *_a, **_k: None)
    monkeypatch.setattr(run_batch, "stage_case_references", _stage)

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "POST" and path == "/api/workflow/start":
            start_hits.append(path)
        return {}

    monkeypatch.setattr(run_batch, "api_json", _api)
    row = run_batch.run_one(
        api="http://fake",
        case=case,
        workflow="bom-extract-03",
        model="m",
        repeat_i=1,
        repeat_n=1,
        category="bom",
        subcategory="extract",
        workspace=tmp_path,
        tee=tee,
        poll_s=0.01,
        max_s=0.02,
    )
    assert row["status"] == "script_error"
    assert "refs_stage_error" in row["notes"]
    assert not start_hits


def test_clear_references_final_get_failure_blocks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "reference.md").write_text("sample", encoding="utf-8")
    (inp / "query.md").write_text("plan", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    get_n = 0

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal get_n
        if method == "GET" and path == "/api/references":
            get_n += 1
            if get_n == 1:
                return {"files": [{"name": "options.json", "type": "knowledge"}]}
            raise RuntimeError("HTTP 503 final list failed")
        if method == "DELETE":
            return {"ok": True}
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    multipart_called = False

    def _multipart(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal multipart_called
        multipart_called = True
        return {}

    monkeypatch.setattr(run_batch, "api_multipart", _multipart)
    with pytest.raises(RuntimeError, match="503"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="bom-extract-03")
    assert not multipart_called


def test_run_one_clear_references_final_get_failure_never_calls_workflow_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_dir = tmp_path / "c1"
    inp = case_dir / "input"
    inp.mkdir(parents=True)
    (inp / "reference.md").write_text("sample", encoding="utf-8")
    (inp / "query.md").write_text("plan", encoding="utf-8")
    q = inp / "query.md"
    case = {"id": "c1", "dir": case_dir, "query": q}
    tee = run_batch.Tee(tmp_path / "tee.log")
    start_hits: list[str] = []
    get_n = 0

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal get_n
        if method == "GET" and path == "/api/references":
            get_n += 1
            if get_n == 1:
                return {"files": [{"name": "options.json", "type": "knowledge"}]}
            raise RuntimeError("HTTP 503 final list failed")
        if method == "DELETE":
            return {"ok": True}
        if method == "POST" and path == "/api/workflow/start":
            start_hits.append(path)
        return {}

    monkeypatch.setattr(run_batch, "api_json", _api)
    multipart_called = False

    def _multipart(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal multipart_called
        multipart_called = True
        return {}

    monkeypatch.setattr(run_batch, "api_multipart", _multipart)
    monkeypatch.setattr(run_batch, "wait_idle", lambda *_a, **_k: None)
    row = run_batch.run_one(
        api="http://fake",
        case=case,
        workflow="bom-extract-03",
        model="m",
        repeat_i=1,
        repeat_n=1,
        category="bom",
        subcategory="extract",
        workspace=tmp_path,
        tee=tee,
        poll_s=0.01,
        max_s=0.02,
    )
    assert row["status"] == "script_error"
    assert "refs_stage_error" in row["notes"]
    assert "503" in row["notes"]
    assert not start_hits
    assert not multipart_called


def test_clear_references_residual_list_blocks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "reference.md").write_text("sample", encoding="utf-8")
    (inp / "query.md").write_text("plan", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    calls = {"get": 0}

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and path == "/api/references":
            calls["get"] += 1
            if calls["get"] == 1:
                return {"files": [{"name": "options.json", "type": "knowledge"}]}
            return {"files": [{"name": "options.json", "type": "knowledge"}]}
        if method == "DELETE":
            return {"ok": True}
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    with pytest.raises(RuntimeError, match="not empty after clear"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="lci-mapping-01")


def test_clear_references_get_failure_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tee = run_batch.Tee(tmp_path / "tee.log")

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and path == "/api/references":
            raise RuntimeError("HTTP 503 refs list down")
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    with pytest.raises(RuntimeError, match="503"):
        run_batch.clear_references("http://fake", tee)


def test_clear_references_empty_list_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tee = run_batch.Tee(tmp_path / "tee.log")
    get_n = 0

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal get_n
        if method == "GET" and path == "/api/references":
            get_n += 1
            return {"files": []}
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    run_batch.clear_references("http://fake", tee)
    assert get_n == 2
