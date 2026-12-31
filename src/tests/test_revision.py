"""Foreground revision copies a parent version and records item notes. No extra delivery gate."""

from __future__ import annotations

import time

from backend.lca.storage import Project, load_json
from tests.test_lca_workflow import (
    URL,
    cited_doc,
    client,
    execute,
    plan,
    revise,
    upload,
)

pytest_plugins = ["tests.test_lca_workflow"]


def _deliver_parent(root):
    def driver(name, prompt, call):
        call("read")
        revise(call, cited_doc(sid))
        assert call("deliver")["accepted"]

    api = client(root, driver)
    sid = upload(api, b"20 kg sludge", "table.txt")
    state = execute(api, plan(sid))
    assert state["status"] == "committed", state.get("reason") or state
    return api, sid, state["version"]


def test_revision_copies_parent_and_notes_without_changing_the_parent(root):
    api, sid, version = _deliver_parent(root)
    parent = api.get(URL + f"/history/foreground/{version}").json()
    extra = upload(api, b"21 kg sludge", "month.txt")
    seen = {}

    def revise_driver(name, prompt, call):
        draft = call("read")["data"]
        assert draft["data"]["items"][0]["id"] == "I17"
        assert draft["data"]["items"][0]["quantity"] == 20
        text = ""
        for alias in ("S1", "S2", "S3", "S4"):
            reply = call("read", source=alias)
            if reply.get("ok") and "条目-用户意见" in reply.get("text", ""):
                text = reply["text"]
                break
        assert "I17" in text and "按新月报重算" in text
        assert "case" in text and version in text
        assert extra in text
        seen["notes"] = text
        call("read")
        reply = call(
            "correct_item",
            item_id="I17",
            ref=extra + "#L1",
            value=21,
            reason="按新月报重算",
            decision="adopted",
        )
        assert reply["ok"], reply
        assert call("deliver")["accepted"]

    request = plan(
        sid,
        extra,
        mode="revise",
        base=version,
        revisions=[{"item_id": "I17", "request": "按新月报重算"}],
        notes="保留运输数据",
    )
    preview = client(root, revise_driver).post(URL + "/preview", json=request)
    assert preview.is_success, preview.text
    shown = preview.json()
    assert "I17" in shown["revision_notes"]["content"]
    assert shown["revision_notes"]["name"] == "条目-用户意见.md"
    assert shown["parent_items"][0]["item_id"] == "I17"
    work = root / "workspace/projects/case"

    def inspect_load(name, prompt, call):
        draft = call("read")["data"]
        assert draft["data"]["items"][0]["quantity"] == 20
        assert (work / "history/foreground" / version / "foreground.json").is_file()
        assert "条目修订说明" in prompt
        assert call("pause", reason="核装载")["ok"]

    loaded = execute(client(root, inspect_load), request)
    assert loaded["status"] == "waiting_input", loaded.get("reason") or loaded
    assert loaded.get("baseline") == version
    state = execute(client(root, revise_driver), request)
    assert state["status"] == "committed", state.get("reason") or state
    assert state["version"] != version
    assert state.get("baseline") == version
    assert api.get(URL + f"/history/foreground/{version}").json() == parent
    revised = api.get(URL + f"/history/foreground/{state['version']}").json()
    assert revised["data"]["items"][0]["quantity"] == 21
    manifest = next(
        item
        for item in api.get(URL).json()["history"]["foreground"]
        if item["version"] == state["version"]
    )
    assert manifest["parent"] == version
    assert "I17" in manifest["changes"]["changed"]
    frozen = load_json(
        root / ".local/projects/case/runs" / state["id"] / "plan.json"
    )
    assert frozen["plan"]["mode"] == "revise"
    assert frozen["baseline"] == version
    assert seen["notes"]


def test_revision_refuses_missing_parent_unknown_item_and_other_nodes(root):
    api, sid, version = _deliver_parent(root)
    request = plan(sid)
    token = api.post(URL + "/preview", json=request).json()["token"]
    for fields in (
        {"mode": "revise"},
        {"mode": "revise", "base": "v9", "notes": "改一项"},
        {
            "mode": "revise",
            "base": version,
            "revisions": [{"item_id": "missing", "request": "改"}],
        },
        {"mode": "new", "base": version},
        {"base": version},
    ):
        body = dict(request, token=token, **fields)
        assert api.post(URL + "/preview", json=body).status_code in (400, 422)
        assert api.post(URL + "/start", json=body).status_code in (400, 422)
    model = dict(
        workflow="model",
        mode="revise",
        base="v1",
        notes="改模型",
        fields={
            "target": "1 kg 污泥",
            "boundary": "厂内",
            "database": "offline",
        },
    )
    assert api.post(URL + "/preview", json=model).status_code in (400, 422)
    assert Project(root, "case").history("foreground")[0]["version"] == version


def test_ordinary_new_run_does_not_load_a_saved_parent(root):
    api, sid, version = _deliver_parent(root)
    work = root / "workspace/projects/case"

    def driver(name, prompt, call):
        draft = call("read")["data"]
        assert draft["data"]["items"] == []
        assert not (work / "history").exists()
        assert call("pause", reason="核对新建")["ok"]

    state = execute(client(root, driver), plan(sid))
    assert state["status"] == "waiting_input"
    assert api.get(URL + f"/history/foreground/{version}").json()["data"]["items"]


def test_revision_restart_reloads_the_saved_draft_and_notes(root):
    api, sid, version = _deliver_parent(root)
    extra = upload(api, b"21 kg sludge", "month.txt")
    visits = []

    def driver(name, prompt, call):
        visits.append(name)
        draft = call("read")["data"]
        assert draft["data"]["items"][0]["quantity"] == 20
        text = ""
        for alias in ("S1", "S2", "S3", "S4"):
            reply = call("read", source=alias)
            if reply.get("ok") and "条目-用户意见" in reply.get("text", ""):
                text = reply["text"]
                break
        assert "按新月报重算" in text
        if len(visits) == 1:
            assert call("pause", reason="稍后继续")["ok"]
            return
        call("read")
        reply = call(
            "correct_item",
            item_id="I17",
            ref=extra + "#L1",
            value=21,
            reason="按新月报重算",
            decision="adopted",
        )
        assert reply["ok"], reply
        assert call("deliver")["accepted"]

    request = plan(
        sid,
        extra,
        mode="revise",
        base=version,
        revisions=[{"item_id": "I17", "request": "按新月报重算"}],
    )
    runner = client(root, driver)
    first = execute(runner, request)
    assert first["status"] == "waiting_input", first.get("reason") or first
    resumed = runner.post(URL + "/resume", json={"notes": "继续修订"})
    assert resumed.is_success, resumed.text
    for _ in range(200):
        state = runner.get(URL + "/run").json()
        if state["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("worker did not stop")
    assert state["status"] == "committed", state.get("reason") or state
    assert api.get(URL + f"/history/foreground/{version}").json()["data"]["items"][0][
        "quantity"
    ] == 20
    assert (
        runner.get(URL + f"/history/foreground/{state['version']}").json()["data"][
            "items"
        ][0]["quantity"]
        == 21
    )


def test_version_source_links_are_bound_to_id_and_original_bytes(root):
    api, sid, version = _deliver_parent(root)
    other = upload(api, b"21 kg sludge", "table.txt")
    prefix = URL + f"/history/foreground/{version}/sources/"
    r = api.get(prefix + sid)
    assert r.status_code == 200 and r.content == b"20 kg sludge"
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert api.get(prefix + other).status_code == 404
    assert api.get(prefix + "missing").status_code == 404
    assert api.get(URL + f"/history/model/{version}/sources/{sid}").status_code == 400
    folder = root / ".local/projects/case/sources" / sid
    (folder / "raw").chmod(0o600)
    (folder / "raw").write_bytes(b"edited")
    assert api.get(prefix + sid).status_code == 400
