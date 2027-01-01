"""Ordinary runs take only the selected originals. No external model or service."""

from __future__ import annotations

import json
from io import BytesIO
from zipfile import ZipFile

import pytest

from backend.lca.planning import Plan
from backend.lca.runner import Runner
from backend.lca.storage import Project, atomic_json, load_json
from harness.tools.shared.control_openlca import system_receipts
from tests.test_lca_workflow import URL, client, doc, execute, plan, upload

pytest_plugins = ["tests.test_lca_workflow"]


@pytest.mark.parametrize(
    "workflow, fields",
    [
        ("foreground", {"product": "水", "basis": "每吨"}),
        ("mapping", {"database": "offline"}),
        ("system_lci", {"target": "水", "boundary": "厂内", "purpose": "inventory"}),
        ("impact_analysis", {"metric": "水", "baseline": "每吨", "scope": "both"}),
    ],
)
def test_identical_raw_inputs_across_nodes(root, workflow, fields):
    work = root / "workspace/projects/case"
    files = [
        b"{broken",
        json.dumps(doc("foreign")).encode(),
        b'[{"type":"system_lci@999","inventory":"v9"}]',
    ]

    def driver(name, prompt, call):
        assert "read(input=" not in prompt and hidden not in prompt
        assert not call("read", source=hidden)["ok"]
        assert not call("read", input="inventory")["ok"]
        assert not (work / "inputs").exists()
        assert not (work / "history").exists()
        for i, (sid, content) in enumerate(zip(ids, files, strict=True), 1):
            assert call("read", source=f"S{i}")["text"].encode() == b"L1: " + content
            assert (work / "sources" / sid / "raw").read_bytes() == content
        assert call("pause", reason="核对范围")["ok"]

    api = client(root, driver)
    hidden = upload(api, b"hidden", "result.json")
    ids = [upload(api, content, "result.json") for content in files]
    request = dict(workflow=workflow, fields=fields, source_ids=ids)
    state = execute(api, request)
    assert state["status"] == "waiting_input", state
    assert state["nodes"] == [workflow]
    frozen = load_json(root / ".local/projects/case/runs" / state["id"] / "plan.json")
    assert [s["id"] for s in frozen["sources"]] == ids
    assert {"baseline", "inventory", "inherited"}.isdisjoint(frozen)
    assert {"input_kind", "inventory", "base"}.isdisjoint(frozen["plan"])
    assert "inputs" not in frozen["nodes"][0]


def test_no_silent_revision_or_binding_even_with_valid_upload_token(root):
    api = client(root)
    sid = upload(api, b"{}", "sample.json")
    request = plan(sid)
    token = api.post(URL + "/preview", json=request).json()["token"]
    assert {"input_kind", "inventory"}.isdisjoint(Plan.model_fields)
    for old in ("sources", "external"):
        legacy = dict(request, input_kind=old, base=None, inventory=None)
        assert api.post(URL + "/preview", json=legacy).json()["token"] == token
    for fields in (
        {"mode": "revise"},
        {"mode": "revise", "base": "v1"},
        {"base": "v1"},
        {"inventory": "v1"},
        {"input_kind": "standard"},
        {"input_kind": "other"},
        {"inputs": {"inventory": "v1"}},
    ):
        for endpoint in ("/preview", "/start", "/resume"):
            body = (
                dict(request, token=token, **fields)
                if endpoint != "/resume"
                else fields
            )
            assert api.post(URL + endpoint, json=body).status_code in (400, 422)
    assert api.get(URL + "/run").json() is None
    assert not (root / "workspace").exists()


def test_old_bound_run_cannot_restart_as_new_but_ordinary_upload_can(root):
    def pause(name, prompt, call):
        assert call("pause", reason="需要补充")["ok"]

    api = client(root, pause)
    sid = upload(api, b"table")
    state = execute(api, plan(sid))
    assert state["status"] == "waiting_input"
    runner = Runner(root, "case", driver=pause)
    path = runner.path / state["id"] / "plan.json"
    frozen = load_json(path)
    for change in (
        {"inventory": {}},
        {"baseline": {}},
        {"nodes": [dict(frozen["nodes"][0], inputs={"inventory": "foreground"})]},
        {"nodes": frozen["nodes"] * 2},
        {"plan": dict(frozen["plan"], input_kind="standard")},
        {"plan": dict(frozen["plan"], mode="revise", base="v1")},
    ):
        atomic_json(path, {**frozen, **change})
        assert api.post(URL + "/resume", json={"notes": "继续"}).status_code == 400
        assert runner.status()["id"] == state["id"]
        assert not runner.p.history("foreground")
    frozen["plan"].update(input_kind="sources", base=None, inventory=None)
    frozen["nodes"][0]["inputs"] = {}
    frozen.update(inventory=None, baseline=None, inherited=[])
    atomic_json(path, frozen)
    resumed = runner.launch(background=False)
    assert resumed["status"] == "waiting_input" and resumed["id"] != state["id"]
    saved = load_json(runner.path / resumed["id"] / "plan.json")
    assert "input_kind" not in saved["plan"]
    assert "inputs" not in saved["nodes"][0]


def test_openlca_receipts_resume_with_the_same_draft_only(root):
    work = root / "workspace/projects/case"
    seen = {}

    def pause(name, prompt, call):
        run = load_json(work / ".run.json")["run_id"]
        folder = work / "runs" / run / "systems"
        if not seen:
            folder.mkdir(parents=True, exist_ok=True)
            for op in ("create_system", "solve_system"):
                record = {"operation": op, "product_system_id": "offline"}
                if op == "solve_system":
                    record["inventory"] = [{"quantity": i} for i in range(7)]
                result = system_receipts.save(folder, record)
                rid = result["system_receipt_id"]
                seen[rid] = system_receipts.read_record(folder, rid)
                if op == "solve_system":
                    assert result["truncated"]
            (folder / "unrelated.json").write_text("{}")
        else:
            for rid, record in seen.items():
                assert system_receipts.read_record(folder, rid) == record
            assert not (folder / "unrelated.json").exists()
        assert call("pause", reason="复核")["ok"]

    api = client(root, pause)
    sid = upload(api, b"study")
    first = execute(api, plan(sid))
    assert first["status"] == "waiting_input", first
    runner = Runner(root, "case", driver=pause)
    saved = runner.p.path / "records" / (first["id"] + "--0") / "systems.json"
    assert load_json(saved) == seen
    again = runner.launch(background=False)
    assert again["status"] == "waiting_input", again
    assert again["id"] != first["id"]

    def fresh(name, prompt, call):
        assert not list((work / "runs").glob("*/systems/*.json"))
        assert call("pause", reason="核实新资料")["ok"]

    assert execute(client(root, fresh), plan(sid))["status"] == "waiting_input"
    assert load_json(saved) == seen


def test_custom_index_review_and_retired_node_manifest_download(root):
    project = Project(root, "case")
    key = "retired"
    data = {"results": [{"code": "r1", "quantity": 3}]}
    schema = {"x-lca-index": "/results", "x-lca-id": "code"}
    project.start(key, "old", data)
    rev = project.read(key)["revision"]
    review = dict(verdict="checked", note="核对", schema=schema)
    with pytest.raises(ValueError, match="条目 ID"):
        project.review(key, "old", rev, "reviewer", item_ids=["missing"], **review)
    project.review(key, "old", rev, "reviewer", item_ids=["r1"], **review)
    rid = "system_" + "a" * 24
    systems = {rid: {"system_receipt_id": rid, "ok": True, "operation": "solve_system"}}
    receipt = project.deliver(
        key,
        "old",
        rev,
        lambda data: [],
        schema=schema,
        metadata={"input_kind": "standard", "inventory_version": "v3"},
        mapping_export={"systems": systems},
    )
    assert receipt["changes"]["added"] == ["r1"]
    assert receipt["reviews"][0]["item_ids"] == ["r1"]
    api = client(root)
    assert api.get(URL).json()["history"][key] == [receipt]
    route = URL + "/history/retired/v1"
    assert api.get(route).json() == data
    with ZipFile(BytesIO(api.get(route + "/archive").content)) as archive:
        assert json.loads(archive.read("retired.json")) == data
        assert json.loads(archive.read("manifest.json"))["systems"] == systems
