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
    monkeypatch.setattr(case, "ROOT", tmp_path)
    monkeypatch.setattr(case, "_head", lambda: "client-revision")
    assert case.main([str(source), "--case", "demo", "--run", "--collect"]) == 1
    [result] = list((tmp_path / ".local/diagnostics").glob("*.zip"))
    with ZipFile(result) as z:
        assert set(z.namelist()) == {"summary.json", "logs.jsonl", "observations.md"}
        report = json.loads(z.read("summary.json"))
        assert report["status"] in ("paused", "waiting_input")
        assert report["invocation"]["client_commit"] == "client-revision"
        assert report["invocation"]["case"] == "demo"
        assert str(source).encode() not in z.read("summary.json")
    assert calls == ["editor"]
    out = capsys.readouterr().out
    assert "logs.jsonl" in out and "模拟补证" in out


def test_unpacked_bundle_matches_zip_and_rejects_links(tmp_path):
    path = bundle(tmp_path)
    folder = tmp_path / "cases"
    with ZipFile(path) as z:
        z.extractall(folder)
    assert case.load_case(folder, "demo") == case.load_case(path, "demo")
    assert case.main([str(folder), "--case", "demo"]) == 0
    evidence = folder / "demo" / "inputs" / "note.txt"
    outside = tmp_path / "note.txt"
    evidence.rename(outside)
    evidence.symlink_to(outside)
    with pytest.raises(ValueError, match="链接"):
        case.load_case(folder, "demo")


def test_collect_is_offline_and_only_includes_checked_version(tmp_path, monkeypatch):
    monkeypatch.setattr(case.httpx, "Client", lambda **kwargs: pytest.fail("network"))
    monkeypatch.setattr(case, "ROOT", tmp_path)
    project = tmp_path / ".local/projects/example"
    run = project / "runs/trial"
    run.mkdir(parents=True)
    (run / "plan.json").write_text('{"prompt":"private"}')
    version = project / "history/foreground/v2"
    version.mkdir(parents=True)
    doc = b'{"coverage":"partial"}\n'
    manifest = dict(
        accepted=True,
        key="foreground",
        metadata={"run": "trial"},
        version="v2",
        digest=hashlib.sha256(doc).hexdigest(),
    )
    receipt = json.dumps(manifest).encode()
    (version / "manifest.json").write_bytes(receipt)
    (version / "foreground.json").write_bytes(doc)
    events = [
        dict(
            type="run_start",
            plan={"prompts": {"editor": "private"}},
            nodes=[{"prompt": "private"}],
        ),
        dict(type="model_start", agent="editor", provider="local", model="fake"),
        dict(
            type="tool_call",
            tool="edit",
            args={"changes": [{"op": "add", "path": "/context", "value": "private"}]},
        ),
        dict(
            type="tool_result",
            ok=True,
            tool="pdf_search",
            result={
                "ok": True,
                "hits": [{"page": 3, "ref": "ref", "snippet": "private"}],
            },
        ),
        dict(
            type="tool_result",
            ok=True,
            tool="pdf_render",
            result=[{"ok": True, "page": 4}, {"data": "private"}],
        ),
        dict(type="tool_result", ok=True, tool="read", result="raw-private\u0085a"),
        dict(
            type="tool_result",
            ok=False,
            tool="edit",
            result="Validation failed for tool edit:\n  - unknown: key\nprivate",
        ),
        dict(type="run_end", status="committed", version="v2", archived=True),
    ]
    data = b"".join(
        (
            json.dumps(
                dict(
                    e,
                    seq=k,
                    project_id="example",
                    run_id="trial",
                    workflow="foreground",
                ),
                ensure_ascii=False,
            )
            + "\n"
        ).encode()
        for k, e in enumerate(events, 1)
    )
    log = run / "logs.jsonl"
    log.write_bytes(data)
    assert case.main(["--collect", "--project", "example", "--run-id", "trial"]) == 0
    out = tmp_path / ".local/diagnostics/example_trial.zip"
    with ZipFile(out) as z:
        assert set(z.namelist()) == {
            "summary.json",
            "logs.jsonl",
            "foreground.json",
            "manifest.json",
            "observations.md",
        }
        assert z.read("foreground.json") == doc
        assert z.read("manifest.json") == receipt
        assert all(b"private" not in z.read(name) for name in z.namelist())
        lines = list(map(json.loads, z.read("logs.jsonl").splitlines()))
        assert len(lines) == len(events)
        assert lines[2]["args"] == {"changes": [{"op": "add", "path": "/context"}]}
        assert lines[3]["result"]["hits"] == [{"page": 3, "ref": "ref"}]
        assert lines[4]["result"]["page"] == 4
        report = json.loads(z.read("summary.json"))
        assert report["logs_filtered"] and report["invocation"] is None
        assert report["models"]["editor"]["model"] == "fake"
        assert report["failed_tools"] == {"edit": 1}
    assert log.read_bytes() == data
    previous = out.read_bytes()
    (version / "foreground.json").write_text("{}")
    with pytest.raises(ValueError, match="不匹配"):
        case.collect("example", "trial")
    assert previous == out.read_bytes()
    (version / "foreground.json").write_bytes(doc)
    manifest["metadata"]["run"] = "wrong"
    (version / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="不匹配"):
        case.collect("example", "trial")


def test_collect_refuses_unbound_or_active_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", tmp_path)
    with pytest.raises(SystemExit):
        case.main(["--collect", "--project", "../bad", "--run-id", "trial"])
    with pytest.raises(SystemExit):
        case.main(["--collect", "--preview"])
    folder = tmp_path / ".local/projects/demo/runs/trial"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text('{"id":"trial","status":"running"}')
    with pytest.raises(ValueError, match="正在|仍在"):
        case.collect("demo", "trial")
    (folder / "state.json").write_text('{"id":"trial","status":"paused"}')
    (folder / "logs.jsonl").write_text(
        '{"project_id":"other","run_id":"trial","workflow":"foreground"}\n'
    )
    with pytest.raises(ValueError, match="不属于"):
        case.collect("demo", "trial")
    assert not list(tmp_path.rglob("*.zip"))


def test_collect_includes_pdf_location_but_no_image_or_operands():
    region = [0.25, 0.4, 0.5, 0.6]
    ref = "synthetic#p.3@0.25,0.4,0.5,0.6"
    call = case._filtered(dict(type="tool_call", args=dict(region=region, page=3)))
    result = case._filtered(
        dict(
            type="tool_result",
            result=[dict(ok=True, region=region, region_ref=ref), dict(data="private")],
        )
    )
    assert call["args"]["region"] == result["result"]["region"] == region
    assert result["result"]["region_ref"] == ref
    assert "private" not in str(result)
    calc = case._filtered(
        dict(
            type="tool_call",
            tool="mcp__calculation__evaluate",
            args=dict(expression="secret", inputs=[dict(name="secret", quantity=5)]),
        )
    )
    assert "secret" not in str(calc)
    filtered = case._filtered(
        dict(
            type="tool_result",
            tool="mcp__calculation__evaluate",
            result=dict(
                ok=True,
                calculation_id="calc_" + "a" * 24,
                places=2,
                inputs=[dict(name="secret")],
                exact="1/3",
                formula="secret",
            ),
        )
    )
    assert filtered["result"] == dict(
        ok=True, calculation_id="calc_" + "a" * 24, places=2
    )
