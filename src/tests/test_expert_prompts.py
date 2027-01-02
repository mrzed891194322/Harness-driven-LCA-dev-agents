"""Only a node's selected method enters its frozen Pi system prompts."""

import hashlib
import json
import threading

import pytest

from backend.lca import pi
from backend.lca.definitions import Catalog
from backend.lca.planning import Plan, _assignment, preview, resolve
from backend.pi_client.process import PiRuntimeClient
from tests.test_mapping_loopback import ROOT, _job, _loopback, _profiles

KEY = "foreground_lci"
METHOD = f"harness/prompt/expert/{KEY}.md"


def request_plan(expert=""):
    return Plan(
        workflow="foreground",
        expert=expert,
        fields={"product": "试验产品", "basis": "1 件"},
        source_ids=["meter"],
        prompts={"foreground.reviewer": "核对批次"},
        models={role: "fixture" for role in ("editor", "reviewer", "calculator")},
    )


def test_method_selection_scope_and_freeze(tmp_path):
    job = _job(tmp_path, b"water 4 kg")
    plan = request_plan(KEY)
    catalog = Catalog(tmp_path)
    before = resolve(tmp_path, job.p, request_plan())
    after = resolve(tmp_path, job.p, plan)
    first, enabled = [preview(t)["nodes"][0] for t in (before, after)]
    method = (tmp_path / METHOD).read_text().strip()
    assert KEY in first["experts"]
    assert "expert" not in first
    assert enabled["expert"] == {"id": KEY, "sha256": hashlib.sha256(method.encode()).hexdigest()}
    assert before["token"] != after["token"]
    for name, role in enabled["agents"].items():
        original = first["agents"][name]
        section = f"专家方法（{KEY}）\n{method}\n"
        assert role["prompt"].count(section) == 1
        assert method not in original["prompt"]
        assert role["prompt"].replace(section, "") == original["prompt"]
        assert role["operations"] == original["operations"]
        assert role["contacts"] == original["contacts"]
        assert role["prompt"].count(enabled["description"]) == 1
        assert ("核对批次" in role["prompt"]) == (name == "reviewer")

    with pytest.raises(ValueError, match="不适用"):
        _assignment(tmp_path, catalog.nodes["model"], plan)
    for name in ("../foreground_lci", "unregistered", "/tmp/x"):
        with pytest.raises(ValueError, match="不适用"):
            resolve(tmp_path, job.p, request_plan(name))
    plan.token = after["token"]
    path = tmp_path / METHOD
    path.write_text("新的研究方法")
    assert resolve(tmp_path, job.p, request_plan())["token"] == before["token"]
    with pytest.raises(ValueError, match="重新预览"):
        job.launch(plan, background=False)
    path.write_text(" ")
    with pytest.raises(ValueError, match="为空"):
        resolve(tmp_path, job.p, plan)
    path.unlink()
    path.symlink_to(tmp_path / "config.toml")
    with pytest.raises(ValueError, match="路径无效"):
        resolve(tmp_path, job.p, plan)


@pytest.mark.skipif(not (ROOT / "node_modules/tsx").is_dir(), reason="requires npm ci")
def test_expert_survives_real_pi_handoffs(tmp_path, monkeypatch):
    job = _job(tmp_path, b"water 4 kg")
    calls = []
    for target in ("reviewer", "calculator", "reviewer", "editor"):
        calls.extend([
            ("mcp__workflow__check_next", {}),
            ("mcp__workflow__send", {"to": target, "message": "检查依据"}),
        ])
    calls.extend([
        ("mcp__workflow__check_next", {}),
        ("mcp__workflow__pause", {"reason": "完成交接验证"}),
    ])
    requests = []
    with _loopback(calls, requests) as model:
        _profiles(tmp_path, model)
        monkeypatch.setenv("PI_RUNTIME_MOCK", "0")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        runtime = PiRuntimeClient(ROOT, private=True)
        monkeypatch.setattr(pi, "shared_runtime", lambda root: runtime)
        plan = request_plan(KEY)
        plan.contacts = {"reviewer": {"calculator": "送核算岗独立验算，收到回复后继续复核。"}}
        task = resolve(tmp_path, job.p, plan)
        plan.token = task["token"]
        threading.Thread(target=model.serve_forever, daemon=True).start()
        try:
            state = job.launch(plan, background=False)
        finally:
            runtime.close()
            model.shutdown()
    assert state["status"] == "waiting_input", state.get("reason")
    assert len(requests) == len(calls)
    text = (tmp_path / METHOD).read_text().strip()
    for index, name in enumerate(("editor", "reviewer", "calculator", "reviewer", "editor")):
        for body in requests[index * 2:index * 2 + 2]:
            system, *others = body["messages"]
            assert system["role"] == "system"
            assert system["content"].count(text) == 1
            assert task["nodes"][0]["agents"][name]["prompt"] in system["content"]
            assert text not in json.dumps(others, ensure_ascii=False)
            note = plan.contacts["reviewer"]["calculator"]
            assert (note in system["content"]) == (name == "reviewer")
        check_result = requests[index * 2 + 1]["messages"][-1]
        assert check_result["role"] == "tool"
        assert (note in str(check_result["content"])) == (name == "reviewer")
