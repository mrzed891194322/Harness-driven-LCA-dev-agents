from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.lca.api import router
from backend.lca.journal import Journal
from backend.lca.runner import Runner


def setup(tmp_path, project="case", run="run1"):
    folder = Runner(tmp_path, project)._run_path(run)
    folder.mkdir()
    return Journal(folder, project, "foreground")


def client(tmp_path):
    app = FastAPI()
    app.include_router(router(tmp_path))
    return TestClient(app)


def test_activity_pairs_calls_and_updates_without_changing_journal(tmp_path):
    log = setup(tmp_path)
    api = client(tmp_path)
    url = "/api/lca/projects/case/runs/run1/activity"
    meta = dict(node="foreground", agent="editor", turn_id="t1")
    log.append("run_start", plan={"prompt": "private prompt"})
    log.append("node", node="foreground", message="前景清单")
    log.append("turn", **meta, sequence=1)
    log.append("model_start", model="missing-turn")
    log.append("model_start", **meta, model="test-model")
    log.append(
        "tool_call", **meta, call_id="a", tool="mcp__harness_control__read", args={}
    )
    log.append(
        "tool_call",
        **meta,
        call_id="b",
        tool="mcp__harness_control__deliver",
        args={"revision": 1, "api_key": "secret-value"},
    )

    initial = api.get(url)
    assert initial.status_code == 200
    assert [i["state"] for i in initial.json()["items"] if i["type"] == "tool"] == [
        "pending",
        "pending",
    ]

    log.append(
        "tool_result",
        **meta,
        call_id="b",
        tool="mcp__harness_control__deliver",
        ok=True,
        result={"ok": False, "errors": ["缺少依据"]},
        duration_ms=4,
    )
    log.append(
        "tool_result",
        **meta,
        call_id="a",
        tool="mcp__harness_control__read",
        ok=True,
        result={"text": "长" * 7000},
    )
    log.append("send", **meta, to="reviewer", message="请检查")
    log.append("rejected", **meta, tool="deliver", error="缺少依据")
    log.append("artifact", data={"private": "full artifact"})
    before = log.path.read_bytes()

    response = api.get(url)
    data = response.json()
    items = data["items"]
    assert [i["type"] for i in items] == [
        "node",
        "turn",
        "tool",
        "tool",
        "send",
        "rejected",
    ]
    assert items[1]["model"] == "test-model"
    assert items[2]["state"] == "ok"
    assert items[2]["truncated"] == ["result"]
    assert len(items[2]["result"]) == 6000
    assert items[3]["state"] == "err"
    assert "缺少依据" in items[3]["error"]
    assert "secret-value" not in response.text
    assert "private prompt" not in response.text
    assert "full artifact" not in response.text
    assert log.path.read_bytes() == before

    with log.path.open("ab") as stream:
        stream.write(b'{"type":')
    assert api.get(url).json()["items"] == items

    setup(tmp_path, "other", "run2")
    assert api.get("/api/lca/projects/other/runs/run1/activity").status_code == 404
    assert api.get("/api/lca/projects/case/runs/missing/activity").status_code == 404


def test_activity_window_keeps_turn_context_and_handles_missing_log(tmp_path):
    log = setup(tmp_path)
    api = client(tmp_path)
    url = "/api/lca/projects/case/runs/run1/activity"
    meta = dict(node="foreground", agent="editor", turn_id="t1")
    log.append("turn", **meta, sequence=2)
    log.append("model_start", **meta, model="test-model")
    for i in range(301):
        log.append("tool_call", **meta, call_id=str(i), tool="read", args={"i": i})
    log.append("model_end", **meta, status="error", error_kind="connection")

    data = api.get(url).json()
    assert len(data["items"]) == 300
    assert data["total"] == 303
    assert data["context"]["model"] == "test-model"
    assert data["context"]["sequence"] == 2
    assert data["items"][0]["ended"] is True
    assert data["items"][-1]["type"] == "error"

    log.path.unlink()
    assert api.get(url).json()["available"] is False

    other = setup(tmp_path, "other", "run2")
    log.path.symlink_to(other.path)
    assert api.get(url).status_code == 400
