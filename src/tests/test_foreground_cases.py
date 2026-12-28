"""Synthetic bundles and local HTTP test client only."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.agents.assignment_models import save_default_model
from backend.lca.api import router
from scripts import foreground_case as case


def bundle(tmp_path, *, tamper=False, evidence="inputs/note.txt"):
    contents = {
        "plan.json": json.dumps({"product": "sample", "basis": "1 unit"}).encode(),
        evidence: b"source",
        "inputs/second.csv": b"day,unit",
    }
    path = tmp_path / "session.zip"
    with ZipFile(path, "w") as z:
        hashes = {
            key: hashlib.sha256(data).hexdigest() for key, data in contents.items()
        }
        z.writestr("cases.json", json.dumps({"demo": hashes}))
        for key, data in contents.items():
            z.writestr("demo/" + key, data + b"x" if tamper else data)
        z.writestr("demo/inputs/not-selected.txt", "ignore")
        z.writestr("review.md", "not for use by the model")
    return path


def test_no_network_or_workspace_by_default(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(case.httpx, "Client", lambda **kwargs: pytest.fail("network"))
    path = str(bundle(tmp_path))
    assert case.main([path]) == 0 and "demo" in capsys.readouterr().out
    assert case.main([path, "--case", "demo"]) == 0
    assert list(tmp_path.iterdir()) == [Path(path)]
    with pytest.raises(SystemExit):
        case.main([path, "--case", "demo", "--r"])
    with pytest.raises(SystemExit):
        case.main([path, "--run"])


def test_only_declared_verified_evidence(tmp_path):
    selection = case.load_case(bundle(tmp_path), "demo")
    assert selection is not None
    fields, docs = selection
    assert fields["product"] == "sample"
    assert docs == {"note.txt": b"source", "second.csv": b"day,unit"}
    with pytest.raises(ValueError, match="摘要"):
        case.load_case(bundle(tmp_path, tamper=True), "demo")
    with pytest.raises(ValueError, match="inputs/"):
        case.load_case(bundle(tmp_path, evidence="inputs/../review.md"), "demo")


def test_local_case_preview_and_explicit_start(tmp_path, monkeypatch, capsys):
    root = Path(__file__).resolve().parents[2]
    shutil.copytree(root / "harness", tmp_path / "harness")
    calls = []

    def driver(name, prompt, call):
        calls.append(name)
        assert (
            "note.txt" in prompt
            and "second.csv" in prompt
            and "review.md" not in prompt
        )
        call("pause", reason="模拟补证")

    app = FastAPI()
    app.include_router(router(tmp_path, driver=driver))
    api = TestClient(app)
    source = bundle(tmp_path)
    selection = case.load_case(source, "demo")
    assert selection is not None
    fields, docs = selection
    assert case.submit(api, "preview", fields, docs, False) == 0
    project = api.get("/api/lca/projects/preview").json()
    assert project["run"] is None and len(project["sources"]) == 2 and not calls
    with pytest.raises(ValueError, match="默认模型"):
        case.submit(api, "unconfigured", fields, docs, True)
    save_default_model(tmp_path, "test/fake")
    monkeypatch.setattr(case.httpx, "Client", lambda **kwargs: api)
    assert case.main([str(source), "--case", "demo", "--run"]) == 1
    assert calls == ["editor"]
    out = capsys.readouterr().out
    assert "logs.jsonl" in out and "模拟补证" in out
