"""A real FastAPI → planning → queue → LangGraph → tools → history walk, without remote models."""

from __future__ import annotations

import json
import re
import shutil
import time
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.lca.api import router
from backend.lca.definitions import Catalog, mapping_eligible, validate
from backend.lca.planning import Plan, resolve
from backend.lca.runner import Runner
from backend.lca.storage import Project

ROOT = Path(__file__).resolve().parents[2]
URL = "/api/lca/projects/case"


@pytest.fixture
def root(tmp_path):
    shutil.copytree(
        ROOT / "harness",
        tmp_path / "harness",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return tmp_path


def client(root, driver=None):
    app = FastAPI()
    app.include_router(router(root, driver=driver))
    return TestClient(app)


def upload(api, raw, name="anything"):
    r = api.post(URL + "/sources", params={"name": name}, content=raw)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def record(ref):
    return dict(
        id="I17",
        role="flow",
        flow="污泥",
        process="P1",
        scenario="S1",
        direction="output",
        exchange="waste",
        kind="waste",
        quantity=20,
        unit="kg",
        basis="B1",
        state="known",
        trace=[
            dict(
                fields=["quantity"],
                origin="source",
                actor="editor",
                raw={"value": 20, "unit": "kg"},
                ref=ref + "#C17",
            )
        ],
    )


def doc(ref):
    return dict(
        id="foreground",
        type="foreground@5",
        reference_flow={"name": "污水处理", "quantity": 1, "unit": "m³"},
        context={"basis": "per m³"},
        coverage="complete",
        gaps=[],
        data={"items": [record(ref)]},
    )


def _exchange_token(row):
    return f"{row['exchange']}_{row['direction']}"


def _source_args(row):
    trace = next(t for t in row["trace"] if t.get("origin") == "source")
    raw = trace.get("raw") or {}
    return dict(
        id=row["id"],
        flow=row["flow"],
        process=row["process"],
        kind=row["kind"],
        ref=trace["ref"],
        value=raw.get("value", row["quantity"]),
        unit=raw.get("unit", row["unit"]),
    )


def _revise_foreground(call, data):
    items = list((data.get("data") or {}).get("items") or [])
    if data.get("coverage") == "no_data":
        reply = call(
            "declare_no_data",
            evidence=list(data.get("evidence") or []),
            gaps=list(data.get("gaps") or []),
        )
        assert reply["ok"], reply
        return
    summary = call(
        "set_summary",
        reference_flow=data["reference_flow"],
        coverage=data["coverage"],
        gaps=list(data.get("gaps") or []),
    )
    assert summary["ok"], summary
    have = {row["id"] for row in call("read")["data"]["data"]["items"]}
    pending = [row for row in items if row["id"] not in have]
    pending.sort(key=lambda row: 0 if row.get("role") in ("parameter", "observation") else 1)
    flows, observations, parameters, missing = [], [], [], []
    for row in pending:
        calc = next(
            (
                t.get("calculation_id")
                for t in row.get("trace", [])
                if t.get("calculation_id")
            ),
            None,
        )
        if calc:
            payload = dict(
                id=row["id"],
                flow=row["flow"],
                process=row["process"],
                kind=row["kind"],
                calculation_id=calc,
            )
            if row["role"] == "parameter":
                reply = call(
                    "adopt_calculated_parameter", basis=row["basis"], **payload
                )
            elif row["role"] == "observation":
                reply = call(
                    "adopt_calculated_observation",
                    basis=row["basis"],
                    exchange=_exchange_token(row),
                    **payload,
                )
            else:
                reply = call(
                    "adopt_calculated_flow",
                    exchange=_exchange_token(row),
                    **payload,
                )
            assert reply["ok"], reply
            continue
        args = _source_args(row)
        if row.get("state") == "unknown":
            source = next(t for t in row["trace"] if t.get("origin") == "source")
            missing_row = dict(
                id=row["id"],
                flow=row["flow"],
                process=row["process"],
                kind=row["kind"],
                ref=source["ref"],
                missing=row.get("reason") or source.get("raw", {}).get("value"),
            )
            if row["role"] == "parameter":
                missing.append(("add_missing_parameters", dict(missing_row, basis=row["basis"])))
            elif row["role"] == "observation":
                missing.append(
                    (
                        "add_missing_observations",
                        dict(
                            missing_row,
                            basis=row["basis"],
                            exchange=_exchange_token(row),
                        ),
                    )
                )
            else:
                missing.append(
                    ("add_missing", dict(missing_row, exchange=_exchange_token(row)))
                )
            continue
        if row["role"] == "parameter":
            parameters.append(dict(args, basis=row["basis"]))
        elif row["role"] == "observation":
            observations.append(
                dict(args, basis=row["basis"], exchange=_exchange_token(row))
            )
        elif row["role"] in ("total", "component"):
            raise AssertionError("grouped rows need add_grouped_flows in the test driver")
        else:
            flows.append(dict(args, exchange=_exchange_token(row)))
    if flows:
        assert call("add_flows", rows=flows)["ok"]
    if observations:
        assert call("add_observations", rows=observations)["ok"]
    if parameters:
        assert call("add_parameters", rows=parameters)["ok"]
    for action, row in missing:
        assert call(action, rows=[row])["ok"]


def revise(call, data):
    reply = call("edit", changes=[{"op": "replace", "path": "", "value": data}])
    if reply.get("ok"):
        return
    if (
        reply.get("code") == "permission_denied"
        and isinstance(data, dict)
        and data.get("type") == "foreground@5"
    ):
        _revise_foreground(call, data)
        return
    assert reply["ok"], reply


def cited_doc(ref, locator="L1"):
    data = doc(ref)
    data["data"]["items"][0]["trace"][0]["ref"] = f"{ref}#{locator}"
    return data


def plan(*ids, kind=None, **overrides):
    return dict(
        workflow="foreground",
        **({"input_kind": kind} if kind else {}),
        fields={"product": "污泥", "basis": "per m³"},
        source_ids=list(ids),
        **overrides,
    )


def execute(api, request):
    response = api.post(URL + "/preview", json=request)
    assert response.is_success, response.text
    preview = response.json()
    start = api.post(URL + "/start", json={**request, "token": preview["token"]})
    assert start.is_success, start.text
    for _ in range(200):
        state = api.get(URL + "/run").json()
        if state["status"] != "running":
            return state
        time.sleep(0.02)
    raise AssertionError("worker did not stop")


def test_mixed_upload_direct_repair_archive_revision_and_mapping(root):
    visits = []
    path = root / "workspace/projects/case/current/foreground.json"
    stored = root / ".local/projects/case/current/foreground.json"

    def driver(name, prompt, call):
        visits.append(name)
        draft = call("read")["data"]
        assert name == "editor"
        if draft["type"] == "foreground@5":
            if len(visits) == 1:
                assert "C17" in call("read", source=ids[0])["text"]
                assert "20 kg" in call("read", source=ids[1])["text"]
                assert "二" in call("read", source=ids[2])["text"]
                refused = call("deliver")
                assert refused["errors"]
                assert not Project(root, "case").history("foreground")
                bad = call(
                    "add_flows",
                    rows=[
                        dict(
                            id="I17",
                            flow="污泥",
                            process="P1",
                            kind="waste",
                            exchange="waste_output",
                            ref="S1#Sheet!C17",
                            value="20 kg",
                            unit="kg",
                        )
                    ],
                )
                assert not bad["ok"]
                revise(call, cited_doc(ids[0], "Sheet!C17"))
            else:
                assert draft["data"]["items"] == []
                revise(call, cited_doc(ids[0], "Sheet!C17"))
        else:
            assert draft["type"] == "mapping@4"
            assert not call("read", input="inventory")["ok"]
            assert "C17" in call("read", source=ids[0])["text"]
            assert "二" in call("read", source=ids[2])["text"]
            assert not (path.parents[1] / "inputs").exists()
            draft["gaps"] = ["待确认候选"]
            draft["data"]["items"] = [
                dict(
                    id="M17",
                    flow="污泥",
                    quantity=20,
                    unit="kg",
                    state="pending",
                    reason="待核对地域",
                    candidates=[],
                    trace=record(ids[0])["trace"],
                )
            ]
            revise(call, draft)
        assert call("deliver")["accepted"]

    api = client(root, driver)
    data = BytesIO()
    book = Workbook()
    book.active["C17"] = 20
    book.create_sheet("more")["B1"] = "备注"
    book.save(data)
    ids = [
        upload(api, data.getvalue(), "name.without.xlsx.suffix"),
        upload(api, b"20 kg", "name.without.xlsx.suffix"),
        upload(api, "二".encode(), "notes.txt"),
    ]
    req = plan(*ids)
    pre = api.post(URL + "/preview", json=req).json()
    assert [n["id"] for n in pre["nodes"]] == ["foreground"]
    assert (
        api.post(
            URL + "/start", json={**req, "token": pre["token"], "notes": "changed"}
        ).status_code
        == 400
    )
    assert execute(api, req)["status"] == "committed"
    assert visits == ["editor"]
    saved_v1 = api.get(URL + "/history/foreground/v1").json()
    assert saved_v1["coverage"] == "complete"
    assert saved_v1["data"]["items"][0]["id"] == "I17"
    assert saved_v1["data"]["items"][0]["quantity"] == 20
    assert saved_v1["data"]["items"][0]["trace"][0]["ref"] == ids[0] + "#Sheet!C17"
    old = plan(*ids, kind="standard", mode="revise", base="v1")
    assert not api.post(URL + "/preview", json=old).is_success
    new = execute(api, plan(*ids))
    assert new["version"] == "v2"
    assert visits == ["editor", "editor"]
    saved = stored.read_bytes()
    assert (
        execute(
            api,
            {
                "workflow": "mapping",
                "fields": {"database": "test"},
                "input_kind": "external",
                "source_ids": ids,
            },
        )["status"]
        == "committed"
    )
    assert visits == ["editor"] * 3
    assert saved == stored.read_bytes()
    assert not path.exists()
    project = api.get(URL).json()
    assert project["history"]["foreground"][0]["parent"] is None
    assert len(project["history"]["foreground"]) == 2
    metadata = project["history"]["mapping"][0]["metadata"]
    assert {"input_kind", "inventory_version", "conversion"}.isdisjoint(metadata)
    assert metadata["source_ids"] == ids
    assert metadata["plan_fields"] == {"database": "test"}
    assert not metadata.get("has_notes")
    zipdata = api.get(URL + "/history/foreground/v1/archive")
    with ZipFile(BytesIO(zipdata.content)) as z:
        assert set(z.namelist()) == {"foreground.json", "manifest.json"}
        archived = json.loads(z.read("foreground.json"))
        assert archived["data"]["items"][0]["quantity"] == 20
        assert archived["data"]["items"][0]["trace"][0]["ref"] == ids[0] + "#Sheet!C17"


def test_continue_clears_work_and_reloads_archived_draft(root):
    actors = []

    def driver(name, prompt, call):
        actors.append(name)
        draft = call("read")["data"]
        if len(actors) == 1:
            revise(call, cited_doc(sid))
            assert call("pause", reason="缺少基准")["ok"]
            return
        else:
            assert draft["context"]["basis"] == "fixed"
            assert call("read", source=extra)["text"] == "L1: receipt"
        assert call("deliver")["ok"]

    api = client(root, driver)
    sid = upload(api, b"20 kg")
    state = execute(api, plan(sid))
    assert state["status"] == "waiting_input"
    assert api.get(URL).json()["history"]["foreground"] == []
    curr = api.get(URL).json()["current"]["foreground"]
    curr["data"]["context"]["basis"] = "fixed"
    assert api.put(URL + "/current/foreground", json=curr).is_success
    assert not api.put(URL + "/current/foreground", json=curr).is_success
    extra = upload(api, b"receipt")
    r = Runner(root, "case", driver=driver)
    stale = root / "workspace/projects/case/temporary"
    stale.write_text("must not survive a restart")
    resumed = r.launch(source_ids=[extra], notes="补充", background=False)
    assert resumed["status"] == "committed", resumed
    metadata = r.p.history("foreground")[0]["metadata"]
    assert metadata["has_notes"] and metadata["source_ids"] == [sid, extra]
    assert not stale.exists()
    assert resumed["id"] != state["id"]
    log = r.path / resumed["id"] / "logs.jsonl"
    assert json.loads(log.read_text().splitlines()[0])["restart_of"] == state["id"]
    assert actors == ["editor", "editor"]


def test_choices_are_explicit_and_personal_definitions_resolve(root):
    api = client(root)
    s = upload(api, b"\x00unreadable", "../../any.foo")
    assert not (root / "any.foo").exists()
    assert not api.post(URL + "/preview", json=plan(s, kind="standard")).is_success
    assert (
        len(api.post(URL + "/preview", json=plan(s, kind="sources")).json()["nodes"])
        == 1
    )
    assert (
        len(api.post(URL + "/preview", json=plan(s, kind="external")).json()["nodes"])
        == 1
    )
    standard = upload(api, json.dumps(doc("origin")).encode(), "file.dat")
    compiled = resolve(root, Project(root, "case"), Plan(**plan(standard)))
    assert {"inventory", "baseline", "inherited"}.isdisjoint(compiled)
    assert json.loads(Path(compiled["sources"][0]["path"]).read_bytes()) == doc(
        "origin"
    )
    assert (
        api.post("/api/lca/prompts", json={"name": "常用", "text": "按湿基"}).json()[
            "prompts"
        ]["常用"]
        == "按湿基"
    )
    loc = root / ".local/harness"
    node = loc / "nodes/mine/node.yaml"
    node.parent.mkdir(parents=True)
    raw = {
        "id": "mine",
        "title": "个人节点",
        "output": "foreground",
        "entry": "writer",
        "agents": {"writer": {"task": "核算", "write": ["foreground"]}},
    }
    node.write_text(yaml.safe_dump(raw))
    (loc / "workflows").mkdir()
    (loc / "workflows/mine.yaml").write_text("id: mine\ntitle: Mine\ntarget: mine\n")
    assert Catalog(root).nodes["mine"].delivery.by == "writer"
    raw["agents"]["worker"] = {"task": "test"}
    node.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="唯一交卷人"):
        Catalog(root)
    node.unlink()
    (loc / "workflows/mine.yaml").unlink()
    (loc / "workflows/foreground.yaml").write_text("{}")
    with pytest.raises(ValueError, match="冲突"):
        Catalog(root)


def test_structural_only_and_coverage(root):
    fg = Catalog(root).schemas["foreground"]
    data = doc("source")
    item = data["data"]["items"][0]
    item["quantity"] = 30
    assert validate(data, fg, {"source_ids": ["source"]})[0]["code"] == "adoption"
    item["trace"][0]["correction"] = dict(
        value=30, reason="核对更正单", actor="editor", decision="adopted"
    )
    assert not validate(data, fg, {"source_ids": ["source"]})
    assert validate(data, fg, {"source_ids": ["other"]})
    item.update(quantity=None, state="unknown")
    assert validate(data, fg)
    item["reason"] = "missing"
    data.update(coverage="partial", gaps=["quantity missing"])
    assert not validate(data, fg)
    data.update(coverage="no_data", data={"items": []})
    assert validate(data, fg)
    data["evidence"] = ["source#p2"]
    assert not validate(data, fg)
    assert validate(data, fg, {"conversion": True})


def test_only_selected_copies_visible_then_publish_and_clear(root):
    work = root / "workspace/projects/case"
    long_term = root / ".local/projects/case"
    other = root / "workspace/projects/other/keep"
    other.parent.mkdir(parents=True)
    other.write_text("other")
    work.mkdir()
    (work / "stale").write_text("remove")
    (work / "old-link").symlink_to(other)
    runs = []

    def driver(name, prompt, call):
        assert not (work / "stale").exists() and not (work / "old-link").exists()
        assert str(work) not in prompt and ".local" not in prompt and "S1" in prompt
        assert not (work / "sources" / hidden).exists()
        assert not call("read", source=hidden)["ok"]
        raw = work / "sources" / selected / "raw"
        assert not raw.samefile(long_term / "sources" / selected / "raw")
        assert call("read", source=selected)["text"] == "L1: sample 20 kg"
        assert (work / "schemas/foreground.json").is_file()
        assert (work / "current/foreground.json").is_file()
        assert call("read")["ok"]
        if not runs:
            assert not (long_term / "current").exists()
            assert call("send", to="calculator", message="复核")["ok"]
        elif name == "calculator":
            assert call("send", to="editor", message="已复核")["ok"]
        else:
            assert not call("deliver")["ok"]
            revise(call, cited_doc(selected))
            assert call("deliver")["ok"]
            assert not (long_term / "history/foreground/v1").exists()
            (work / "unrelated.txt").write_text("do not archive")
        runs.append(name)

    api = client(root, driver)
    selected = upload(api, b"sample 20 kg")
    hidden = upload(api, b"secret")
    req = plan(
        selected, kind="sources", notes="Authorization: Bearer secret_example_123"
    )
    assert api.post(URL + "/preview", json=req).is_success and (work / "stale").exists()
    state = execute(api, req)
    assert state["status"] == "committed", state["reason"]
    assert not (long_term / "unrelated.txt").exists()
    log = long_term / "runs" / state["id"] / "logs.jsonl"
    text = log.read_text("utf-8")
    assert "secret_example_123" not in text
    records = [json.loads(row) for row in text.splitlines()]
    assert records[-1]["type"] == "run_end"
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))
    assert all(r["time"] and r["run_id"] == state["id"] for r in records)
    assert [(r["agent"], r["to"]) for r in records if r["type"] == "send"] == [
        ("editor", "calculator"),
        ("calculator", "editor"),
    ]
    assert any(
        r["type"] == "delivery" and r["agent"] == "editor" and r["to"] == "project"
        for r in records
    )
    assert any(r["type"] == "tool_result" and not r["ok"] for r in records)
    assert [r["call_id"] for r in records if r["type"] == "tool_call"] == [
        r["call_id"] for r in records if r["type"] == "tool_result"
    ]
    delivered = records[-2]["data"]
    assert delivered["data"]["items"][0]["quantity"] == 20
    assert delivered["data"]["items"][0]["trace"][0]["ref"] == selected + "#L1"
    assert all(not e["type"].startswith("tool_") for e in state["events"])

    raw = api.get(URL + "/history/foreground/v1").content
    chosen = upload(api, raw, "archive.json")

    def next_task(name, prompt, call):
        assert not (work / "unrelated.txt").exists()
        assert [p.name for p in (work / "sources").iterdir()] == [chosen]
        assert not (work / "inputs").exists()
        assert not call("read", input="inventory")["ok"]
        assert not call("read", source=selected)["ok"]
        archived = json.loads(re.sub(r'(^|[\r\n])L[0-9]+: ', r'\1', call("read", source=chosen)["text"]))
        assert archived["data"]["items"][0]["quantity"] == 20
        assert archived["data"]["items"][0]["trace"][0]["ref"] == selected + "#L1"
        assert call("pause", reason="缺少目标数据")["ok"]

    later = execute(
        client(root, next_task),
        dict(
            workflow="mapping",
            fields={"database": "test"},
            source_ids=[chosen],
        ),
    )
    assert later["status"] == "waiting_input", later["reason"]
    assert log.read_text("utf-8") == text and other.read_text() == "other"
    assert (long_term / "sources" / hidden / "raw").read_bytes() == b"secret"


def test_gui_window_is_not_the_archive(root, monkeypatch):
    from backend.lca import runner

    def many_events(root, spec, emit, stopped, *, driver):
        for n in range(312):
            emit({"event": "tool", "agent": "editor", "tool": f"action-{n}"})
        return {"status": "needs_attention", "reason": "budget"}

    monkeypatch.setattr(runner, "run_node", many_events)
    r = Runner(root, "case")
    job = Plan(**plan(kind="sources", notes="study"))
    job.token = resolve(root, r.p, job)["token"]
    state = r.launch(job, background=False)
    gui = state["events"]
    assert len(gui) == 300 and gui[0]["tool"] == "action-12"
    log = r.path / state["id"] / "logs.jsonl"
    records = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["tool"] for x in records if x["type"] == "tool"] == [
        f"action-{n}" for n in range(312)
    ]
    assert not r.p.history("foreground")
    assert r.p.checkpoint(state["id"] + "--0")["data"] == {"items": []}


def test_workspace_symlink_and_worker_lock_prevent_cleanup(root):
    target = root / "never-delete"
    target.mkdir()
    sentinel = target / "keep"
    sentinel.write_text("untouched")
    work = root / "workspace/projects/case"
    work.parent.mkdir(parents=True)
    work.symlink_to(target, target_is_directory=True)
    r = Runner(root, "case")
    job = Plan(**plan(kind="sources", notes="study"))
    job.token = resolve(root, r.p, job)["token"]
    with r._acquire(), pytest.raises(ValueError, match="已有任务"):
        r.launch(job, background=False)
    with pytest.raises(ValueError, match="unsafe"):
        r.launch(job, background=False)
    assert sentinel.read_text() == "untouched"


def test_older_parent_is_not_the_version_allocator(root):
    def driver(name, prompt, call):
        call("read")
        revise(call, cited_doc(sid))
        call("deliver")

    api = client(root, driver)
    sid = upload(api, b"20 kg")
    assert execute(api, plan(sid, kind="sources"))["version"] == "v1"
    for num in (2, 3):
        assert not api.post(URL + "/preview", json=plan(sid, base="v1")).is_success
        state = execute(api, plan(sid))
        assert state["version"] == f"v{num}", state
    saved_v2 = api.get(URL + "/history/foreground/v2").json()
    assert saved_v2["data"]["items"][0]["quantity"] == 20
    assert saved_v2["data"]["items"][0]["trace"][0]["ref"] == sid + "#L1"
    assert api.get(URL).json()["history"]["foreground"][0]["parent"] is None
    assert not (root / "workspace/projects/case/history/foreground/v2").exists()


def test_review_receipt_survives_archive_without_signing_a_later_edit(root):
    visits = []

    def driver(name, prompt, call):
        visits.append(name)
        draft = call("read")["data"]
        if len(visits) == 1:
            assert draft["type"] == "foreground@5"
            revise(call, cited_doc(sid))
            assert not call("review", verdict="checked", note="编辑自签")["ok"]
            assert call("send", to="reviewer", message="核对计量依据")["ok"]
        elif name == "reviewer":
            assert call(
                "review", verdict="checked", note="原记录已核对", item_ids=["I17"]
            )["ok"]
            assert call("send", to="editor", message="请补充工序说明")["ok"]
        else:
            assert call(
                "set_summary",
                reference_flow=draft["reference_flow"],
                coverage="partial",
                gaps=["补充工序说明"],
            )["ok"]
            preview = call("validate")
            assert preview["valid"] and "unreviewed_reason" in preview["review_warning"]
            refused = call("deliver")
            assert (
                not refused["accepted"]
                and refused["errors"][0]["code"] == "review_outdated"
            )
            assert not call("deliver", unreviewed_reason="  。 ")["accepted"]
            assert call(
                "deliver", unreviewed_reason="仅补充工序说明，原读数与依据未改"
            )["accepted"]

    api = client(root, driver)
    sid = upload(api, b"20 kg")
    state = execute(api, plan(sid, kind="sources"))
    assert state["status"] == "committed"
    archive = Project(root, "case")
    receipt = archive.history("foreground")[0]
    assert receipt["unreviewed_reason"] == "仅补充工序说明，原读数与依据未改"
    review = receipt["reviews"][0]
    assert review["actor"] == "reviewer" and not review["same_revision"]
    assert review["revision"] + 1 == receipt["revision"]
    assert (archive.path / "records" / receipt["owner"] / "reviews.json").is_file()


def test_exact_receipts_survive_restart_revision_and_export(root, monkeypatch):
    from harness.tools.calculation.main import call as calculate

    work = root / "workspace/projects/case"
    receipts = []

    def evaluate(**args):
        result = calculate("evaluate", args)
        assert not result.is_error
        data = json.loads(result.content[0].text)
        receipts.append(data["calculation_id"])
        return data

    def trace(result):
        return dict(
            origin="derived",
            fields=["quantity"],
            actor="editor",
            ref=sid + "#C17",
            formula=result["formula"],
            inputs=result["inputs"],
            calculation_id=result["calculation_id"],
        )

    def driver(name, prompt, call):
        draft = call("read")["data"]
        run = json.loads((work / ".run.json").read_bytes())["run_id"]
        folder = work / "runs" / run / "calculations"
        folder.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("LCA_CALC_DIR", str(folder))
        if not receipts:
            evaluate(expression="0", unit="kg")  # discarded trial
            evaluate(expression="2", unit="kg")
            rate = evaluate(
                expression="a/3",
                unit="kg/h",
                places=2,
                inputs=[dict(name="a", calculation_id=receipts[1])],
            )
            total = evaluate(
                expression="rate*3",
                unit="kg",
                inputs=[dict(name="rate", calculation_id=receipts[2], item_id="rate")],
            )
            draft = cited_doc(sid)
            row = draft["data"]["items"][0]
            row.update(quantity=total["quantity"], trace=[trace(total)])
            param = dict(
                row,
                id="rate",
                flow="Rate",
                role="parameter",
                kind="rate",
                unit="kg/h",
                quantity=rate["quantity"],
                trace=[trace(rate)],
            )
            del param["direction"], param["exchange"]
            draft["data"]["items"].append(param)
            assert rate["rounded_quantity"] == 0.67
            assert param["quantity"] == 2 / 3 and row["quantity"] == 2
            assert call("edit", changes=[{"op": "replace", "path": "", "value": draft}])[
                "code"
            ] == "permission_denied"
            revise(call, draft)
            saved = call("read")["data"]["data"]["items"]
            assert {item["id"]: item["quantity"] for item in saved} == {
                "I17": 2,
                "rate": 2 / 3,
            }
            original = json.loads(json.dumps(saved))
            target = next(item for item in original if item["id"] == "I17")
            adopted = json.loads(json.dumps(target["trace"][0]))

            def write_saved(row):
                workspace = Project(root, "case", workspace=True)
                current = workspace.read("foreground")
                items = current["data"]["data"]["items"]
                index = next(i for i, item in enumerate(items) if item["id"] == row["id"])
                workspace.edit(
                    "foreground",
                    workspace.owner("foreground"),
                    current["revision"],
                    [dict(op="replace", path=f"/data/items/{index}", value=row)],
                    "editor",
                )
                assert call("read")["ok"]
                return index

            for field, bad in [
                ("formula", "rate*4"),
                ("calculation_id", "calc_" + "0" * 24),
                ("inputs", [dict(adopted["inputs"][0], quantity=0.67)]),
            ]:
                tampered = json.loads(json.dumps(target))
                tampered["trace"][0][field] = bad
                write_saved(tampered)
                assert call("validate")["errors"][0]["code"] == "calculation"
                assert not call("deliver")["ok"]
                write_saved(target)
            tampered = json.loads(json.dumps(target))
            tampered["quantity"] = 2.01
            index = write_saved(tampered)
            assert call("deliver")["errors"][0]["path"] == f"/data/items/{index}/quantity"
            write_saved(target)
        if not paused:
            paused.append(True)
            assert call("pause", reason="确认基准")["ok"]
            return
        assert call("validate")["valid"]
        assert call("deliver")["ok"]

    paused = []
    api = client(root, driver)
    sid = upload(api, b"2 kg")
    state = execute(api, plan(sid))
    assert state["status"] == "waiting_input", state
    saved = (
        root / ".local/projects/case/records" / (state["id"] + "--0/calculations.json")
    )
    assert set(json.loads(saved.read_bytes())) == set(receipts)
    resumed = Runner(root, "case", driver=driver).launch(notes="确认", background=False)
    assert resumed["status"] == "committed", resumed
    assert not api.post(
        URL + "/preview", json=plan(sid, mode="revise", base="v1")
    ).is_success

    def fresh(name, prompt, call):
        assert call("read")["data"]["data"]["items"] == []
        assert not list((work / "runs").glob("*/calculations/*.json"))
        reading = cited_doc(sid)
        reading["data"]["items"][0].update(quantity=2, unit="kg")
        reading["data"]["items"][0]["trace"][0]["raw"] = dict(value=2, unit="kg")
        revise(call, reading)
        assert call("deliver")["accepted"]

    assert execute(client(root, fresh), plan(sid))["version"] == "v2"
    with ZipFile(BytesIO(api.get(URL + "/history/foreground/v2/archive").content)) as z:
        assert "calculations" not in json.loads(z.read("manifest.json"))
    with ZipFile(BytesIO(api.get(URL + "/history/foreground/v1/archive").content)) as z:
        records = json.loads(z.read("manifest.json"))["calculations"]
        assert set(records) == set(receipts[1:])
        assert records[receipts[2]]["exact"] == "2/3"
        assert records[receipts[3]]["quantity"] == 2
    assert len(receipts) == 4


def test_mapping_uses_declared_roles_in_inventory(root):
    def driver(name, prompt, call):
        draft = call("read")["data"]
        assert "reference_flow" not in draft
        source = json.loads(call("read", source=sid)["text"].removeprefix("L1: "))
        assert source == inventory
        assert mapping_eligible(source) == ["I17"]
        draft["reference_flow"] = {
            **source["reference_flow"],
            "ref": sid + "#/reference_flow",
        }
        draft["context"]["database_status"] = "available"
        rid = "provider_" + "c" * 24
        row = dict(
            id="M",
            inventory_id="param",
            flow="污泥",
            quantity=20,
            unit="kg",
            state="matched",
            reason="合成记录",
            candidates=[dict(id="X", name="合成候选", flow_id="Y", unit="kg")],
            adoption=dict(
                status="ready",
                basis="same",
                basis_reason="按收到的湿重",
                basis_quote="湿重",
                boundary="clear",
                fulfillment="not_required",
                boundary_reason="厂内处置",
                provider_receipt_id=rid,
            ),
            selected="X",
            trace=[
                dict(fields=["selected"], origin="tool", actor="search", ref=rid),
                dict(
                    fields=["quantity"],
                    origin="source",
                    actor=name,
                    ref=sid + "#/data/items/0/quantity",
                    raw={"value": 20, "unit": "kg"},
                ),
            ],
        )
        draft["data"]["items"] = [row]
        draft["gaps"] = ["核实范围"]
        for hidden in ("param", "raw", "sub", "group", "I17"):
            row["inventory_id"] = hidden
            revise(call, draft)
            assert call("deliver")["errors"][0]["code"] == "reference"
        del row["inventory_id"]
        revise(call, draft)
        assert call("deliver")["errors"][0]["code"] == "provider"
        assert not Project(root, "case").history("mapping")
        work = root / "workspace/projects/case"
        run = json.loads((work / ".run.json").read_bytes())["run_id"]
        folder = work / "runs" / run / "providers"
        folder.mkdir(parents=True, exist_ok=True)
        record = dict(
            ok=True,
            provider_receipt_id=rid,
            process_id="X",
            flow_id="Y",
            unit="kg",
            reference_amount=1,
            flow_description="按湿重计",
            transport_inputs=dict(status="none_detected"),
        )
        (folder / (rid + ".json")).write_text(json.dumps(record))
        assert call("validate")["valid"]
        assert call("deliver")["ok"]

    api = client(root, driver)
    inventory = doc("external")
    parameter = dict(record("external"), id="param", role="parameter")
    del parameter["direction"], parameter["exchange"]
    rows = inventory["data"]["items"]
    rows[0].update(role="component", parent_id="sub")
    total = dict(record("external"), role="total", map_as="components")
    rows.extend(
        [
            parameter,
            dict(record("external"), id="raw", role="observation", basis="台账"),
            dict(total, id="sub", parent_id="group"),
            dict(total, id="group"),
        ]
    )
    sid = upload(api, json.dumps(inventory).encode(), "inventory.json")
    request = dict(
        workflow="mapping",
        source_ids=[sid],
        fields={"database": "test"},
    )
    result = execute(api, request)
    assert result["status"] == "committed", result
    meta = api.get(URL).json()["history"]["mapping"][0]["metadata"]
    assert meta["source_ids"] == [sid]
    assert {"inventory_ids", "mapping_ids", "inventory_version"}.isdisjoint(meta)
    with ZipFile(
        BytesIO(api.get(URL + "/history/mapping/v1/archive").content)
    ) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["accounting"][0]["quantity"] == 20
        assert manifest["accounting"][0]["process_id"] == "X"
        assert (
            manifest["provider_receipts"][
                manifest["accounting"][0]["provider_receipt_id"]
            ]["flow_id"]
            == "Y"
        )


def test_xlsx_mapping_keeps_amount_and_rejects_invented_sources(root):
    """A single working mapping, with no intermediate inventory on disk or in the plan."""
    base = root / "workspace/projects/case"

    def driver(name, prompt, call):
        assert name == "editor"
        assert not (base / "inputs").exists()
        assert not (base / "schemas/foreground.json").exists()
        assert not (base / "current/foreground.json").exists()
        assert not call("read", input="inventory")["ok"]
        assert not call("read", source=irrelevant)["ok"]
        source = call("read", source="S1")
        assert source["id"] == sid and "[Energy!D6] 120" in source["text"]
        assert source["note"] == "只取实测量"
        assert (
            call("inspect_schema")["schema"]["properties"]["type"]["const"]
            == "mapping@4"
        )
        draft = call("read")["data"]
        draft["gaps"] = ["缺少实际用电地区，无法确定供应过程"]
        trace = dict(
            fields=["quantity"],
            actor=name,
            origin="source",
            raw={"value": 120, "unit": "kWh"},
        )
        row = dict(
            id="power",
            flow="电力",
            quantity=120,
            unit="kWh",
            state="pending",
            reason="用电地区证据不足",
            candidates=[],
            trace=[trace],
        )
        draft["data"]["items"] = [row]
        for wrong in ("S1#Energy!D6", irrelevant + "#Energy!D6", sid):
            trace["ref"] = wrong
            revise(call, draft)
            assert not call("validate")["valid"]
            assert not call("deliver")["accepted"]
        trace["ref"] = sid + "#Energy!D6"
        row["inventory_id"] = "ghost"
        revise(call, draft)
        assert not call("deliver")["accepted"]
        del row["inventory_id"]
        revise(call, draft)
        assert call("validate")["valid"]
        assert call("deliver")["accepted"]

    api = client(root, driver)
    xlsx = BytesIO()
    book = Workbook()
    book.active.title = "Energy"
    book.active["C6"] = "Electricity (kWh)"
    book.active["D6"] = 120
    book.save(xlsx)
    sid = api.post(
        URL + "/sources",
        params={"name": "meter.xlsx", "note": "只取实测量"},
        content=xlsx.getvalue(),
    ).json()["id"]
    irrelevant = upload(api, b"unselected", "meter.xlsx")
    request = dict(workflow="mapping", fields={"database": "test"}, source_ids=[sid])
    result = api.post(URL + "/preview", json=request).json()
    assert [node["id"] for node in result["nodes"]] == ["mapping"]
    node = result["nodes"][0]
    assert "inputs" not in node
    for role in node["agents"].values():
        assert role["prompt"].count("生命周期评价") == 1
        assert "shared_write(name,text)" not in role["prompt"]
        assert "send(to,message)" not in role["prompt"]
        assert "check_access" not in role["prompt"]
    # The direct-input editor should only see direct-input instructions.
    prompt = node["agents"]["editor"]["prompt"]
    assert "inventory_id" not in prompt and "observations" in prompt
    assert "map_record" in node["agents"]["editor"]["actions"]
    assert "map_item" not in node["agents"]["editor"]["actions"]
    assert "map_candidates" in node["agents"]["search"]["actions"]
    assert not {"edit", "map_select", "deliver"} & set(
        node["agents"]["search"]["actions"]
    )
    assert (
        "control_openlca.validate_providers_batch" in node["agents"]["search"]["tools"]
    )
    assert not any("control_openlca" in t for t in node["agents"]["editor"]["tools"])
    state = execute(api, request)
    assert state["status"] == "committed", state
    assert state["nodes"] == ["mapping"]
    project = api.get(URL).json()
    assert (
        project["history"]["foreground"] == []
        and "foreground" not in project["current"]
    )
    with ZipFile(BytesIO(api.get(URL + "/history/mapping/v1/archive").content)) as z:
        assert set(z.namelist()) == {"mapping.json", "manifest.json"}
        value = json.loads(z.read("mapping.json"))
        manifest = json.loads(z.read("manifest.json"))
        assert value["coverage"] == "partial" and value["gaps"]
        row = value["data"]["items"][0]
        assert row["quantity"] == 120 and row["unit"] == "kWh"
        assert row["trace"][0]["ref"] == sid + "#Energy!D6" and "selected" not in row
        assert manifest["metadata"]["source_ids"] == [sid]
        assert "inventory_digest" not in manifest["metadata"]


@pytest.mark.parametrize("workflow", ["foreground", "mapping"])
def test_direct_no_data_is_a_delivery_with_an_evidence_gap(root, workflow):
    def driver(name, prompt, call):
        assert call("read", source=sid)["text"] == "L1: invoice cover"
        draft = call("read")["data"]
        if draft["type"] == "foreground@5":
            assert not call("deliver")["accepted"]
            assert call(
                "declare_no_data",
                evidence=[sid + "#L1 仅封面"],
                gaps=["资料只有封面，无法识别任何用量"],
            )["ok"]
            assert call("deliver")["accepted"]
            return
        draft.update(coverage="no_data", gaps=["资料只有封面，无法识别任何用量"])
        revise(call, draft)
        assert not call("deliver")["accepted"]
        draft["evidence"] = [sid + "#L1 仅封面"]
        revise(call, draft)
        assert call("deliver")["accepted"]

    api = client(root, driver)
    sid = upload(api, b"invoice cover", "fragment.txt")
    request = plan(sid)
    if workflow == "mapping":
        request.update(workflow="mapping", fields={"database": "test"})
    state = execute(api, request)
    assert state["status"] == "committed", state
    data = api.get(URL + f"/history/{workflow}/v1").json()
    assert (
        data["coverage"] == "no_data"
        and not data["data"]["items"]
        and data["gaps"]
        and data["evidence"]
    )


def test_standard_mode_never_guesses_an_inventory(root):
    api = client(root)
    for content in (b"null", b"[]", b"{}", "用电 120 kWh".encode()):
        sid = upload(api, content, "list.json")
        request = dict(
            workflow="mapping",
            input_kind="standard",
            source_ids=[sid],
            fields={"database": "test"},
        )
        assert not api.post(URL + "/preview", json=request).is_success
        request.pop("input_kind")
        assert (
            "inputs" not in api.post(URL + "/preview", json=request).json()["nodes"][0]
        )
    assert not api.post(
        URL + "/preview", json=plan(sid, kind="external", mode="revise")
    ).is_success


def test_uploaded_mapping_requires_amount_and_local_reference_without_binding_inventory(
    root,
):
    def driver(name, prompt, call):
        assert not call("read", input="inventory", index=True)["ok"]
        assert json.loads(call("read", source=sid)["text"].removeprefix("L1: ")) == doc("other")
        data = call("read")["data"]
        assert "reference_flow" not in data
        row = dict(
            id="M1",
            flow="污泥",
            quantity=19,
            unit="kg",
            state="pending",
            reason="待查",
            candidates=[],
            trace=[
                dict(
                    fields=["quantity"],
                    origin="source",
                    actor=name,
                    ref=sid + "#/data/items/0/quantity",
                    raw={"value": 20, "unit": "kg"},
                )
            ],
        )
        data.update(gaps=["查库暂不可用"], data={"items": [row]})
        revise(call, data)
        assert call("deliver")["errors"][0]["code"] == "adoption"
        row["quantity"] = 20
        revise(call, data)
        assert call("deliver")["accepted"]

    api = client(root, driver)
    sid = upload(api, json.dumps(doc("other")).encode(), "ledger.json")
    req = dict(
        workflow="mapping",
        source_ids=[sid],
        fields={"database": "test"},
    )
    state = execute(api, req)
    assert state["status"] == "committed", state
    metadata = api.get(URL).json()["history"]["mapping"][0]["metadata"]
    assert metadata["source_ids"] == [sid]
    assert {"inventory_version", "inventory_digest", "inventory_rows"}.isdisjoint(
        metadata
    )


def test_custom_output_reads_raw_input_and_uses_its_own_type(root):
    # Older copies of the project template can still be opened without scheduling a converter.
    loc = root / ".local/harness"
    for directory in ("nodes/analysis", "schemas", "workflows"):
        (loc / directory).mkdir(parents=True)
    (loc / "workflows/analysis.yaml").write_text(
        "id: analysis\ntitle: Example\ntarget: analysis\nprepare: {external: normalize-foreground}\n"
    )
    (loc / "nodes/analysis/node.yaml").write_text(
        "id: analysis\ntitle: Example\noutput: analysis\nentry: writer\nagents:\n  writer: {task: example, write: [analysis]}\n"
    )
    (loc / "schemas/analysis.json").write_text(
        json.dumps(
            {
                "type": "object",
                "required": ["type", "result"],
                "properties": {
                    "type": {"const": "analysis@3"},
                    "result": {"type": "string"},
                },
            }
        )
    )

    def driver(name, prompt, call):
        assert call("read", source="S1")["text"] == "L1: custom"
        data = call("read")["data"]
        assert data["type"] == "analysis@3"
        assert not call("deliver")["accepted"]
        data.update(result="ok")
        revise(call, data)
        assert call("deliver")["accepted"]

    api = client(root, driver)
    sid = upload(api, b"custom")
    result = execute(api, dict(workflow="analysis", source_ids=[sid]))
    assert result["status"] == "committed", result
    assert result["nodes"] == ["analysis"]
