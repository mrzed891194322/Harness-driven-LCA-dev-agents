"""Offline LangGraph with deterministic roles and the real protected tool controller."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from backend.lca.control import Control
from backend.lca.pi import business_bindings, launch_spec
from backend.lca.runtime import run_node
from backend.lca.storage import Project, atomic_json

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def task(tmp_path):
    def role(contacts, write=True):
        return {
            "contacts": contacts,
            "prompt": "测试岗位",
            "write": ["inventory"] if write else [],
            "model": "provider/model",
            "tools": [],
        }

    spec = {
        "run_id": "run-1",
        "owner": "run-1--0",
        "node_id": "target",
        "project_id": "test",
        "schema": {
            "type": "object",
            "required": ["quantity"],
            "properties": {"quantity": {"type": "number"}},
        },
        "sources": [],
        "inputs": {"other": {"source": "immutable"}},
        "metadata": {},
        "key": "inventory",
        "delivery": {"by": "C"},
        "entry": "C",
        "checkpoint": False,
        "agents": {
            "C": role(["A", "D"]),
            "A": role(["B"]),
            "B": role(["C"]),
            "D": role(["C"], False),
        },
    }
    project = Project(tmp_path, spec["project_id"])
    project.start(spec["key"], spec["owner"], {"quantity": "20 kg"})
    return project, spec


def fix(call):
    assert call("edit", changes=[{"op": "replace", "path": "/quantity", "value": 20}])[
        "ok"
    ]


def test_self_repair_no_auto_dispatch(tmp_path, task):
    project, spec = task
    visits = []
    events = []

    def actor(name, prompt, call):
        visits.append(name)
        assert call("inspect_schema")["schema"] == spec["schema"]
        assert not call("deliver", candidate="bogus")["ok"]
        assert not call("deliver")["ok"]
        assert call("read")["data"]["quantity"] == "20 kg"
        assert call("validate")["valid"] is False
        rejected = call("deliver")
        assert not rejected["accepted"]
        assert rejected["errors"][0]["path"] == "/quantity"
        assert not project.receipt(spec["owner"])
        fix(call)
        assert call("deliver")["accepted"]
        assert not call("edit", changes=[{"op": "remove", "path": "/quantity"}])["ok"]

    out = run_node(tmp_path, spec, events.append, lambda: False, driver=actor)
    assert out["status"] == "accepted"
    assert visits == ["C"] and len(project.history("inventory")) == 1
    calls = [e for e in events if e["event"] == "tool_call"]
    results = [e for e in events if e["event"] == "tool_result"]
    assert len(calls) == len({e["call_id"] for e in calls}) == 9
    assert [e["call_id"] for e in calls] == [e["call_id"] for e in results]
    assert all(e["_archive_only"] and e["agent"] == "C" for e in [*calls, *results])
    assert (
        not results[5]["ok"]
        and results[5]["result"]["errors"][0]["path"] == "/quantity"
    )
    assert calls[6]["args"]["changes"][0]["value"] == 20
    assert results[7]["result"]["receipt"]["version"] == "v1"
    assert run_node(tmp_path, spec, events.append, lambda: False, driver=actor) == out
    assert visits == ["C"]


def test_agent_selected_contacts_and_resume(tmp_path, task):
    project, spec = task
    visits = []

    def actor(name, prompt, call):
        visits.append(name)
        call("read")
        if visits == ["C"]:
            assert not call("deliver")["ok"]
            assert not call("send", to="B", message="非联系人")["ok"]
            assert call("send", to="A", message="请核查")["ok"]
        elif name == "A":
            assert "请核查" in prompt
            assert not call("deliver")["ok"]
            assert call("send", to="B", message="请修改")["ok"]
        elif name == "B" and len(visits) == 3:
            assert call("pause", reason="单位待补充")["ok"]
        elif name == "B":
            assert "单位待补充" in prompt
            fix(call)
            assert call("send", to="C", message="已修改")["ok"]
        else:
            assert call("deliver")["accepted"]

    result = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=actor)
    assert result["status"] == "waiting_input"
    assert not project.receipt(spec["owner"])
    spec["resume"] = True
    result = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=actor)
    assert visits == ["C", "A", "B", "B", "C"]
    assert result["status"] == "accepted"


def test_stops_without_receipt_and_limited_budget(tmp_path, task):
    project, spec = task
    output = run_node(
        tmp_path, spec, lambda e: None, lambda: False, driver=lambda *_: None
    )
    assert output["status"] == "needs_attention"

    def actor(name, prompt, call):
        assert call("send", to="D" if name == "C" else "C", message="please verify")[
            "ok"
        ]

    spec["budget"] = 2
    output = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=actor)
    assert output["status"] == "needs_attention"
    assert not project.receipt(spec["owner"])


def test_read_only_role_and_stale_delivery(tmp_path, task):
    project, spec = task
    reader = Control(project, spec, "D", tmp_path)
    assert not reader.call("edit", changes=[])["ok"]
    assert not reader.call("deliver")["ok"]
    assert not reader.call("read", source="../other-project")["ok"]
    assert reader.call("read", input="other")["data"] == spec["inputs"]["other"]
    author = Control(project, spec, "C", tmp_path)
    author.call("read")
    fix(writer_for_test(project, spec, tmp_path))
    assert not author.call("deliver")["ok"]
    author.call("read")
    author.call("check_next")
    assert author.call("deliver")["accepted"]


def test_submit_after_voluntary_review_and_after_recheck(tmp_path, task):
    project, spec = task
    spec["agents"]["D"]["review"] = True
    spec["agents"]["C"]["review"] = True
    visits = []

    def driver(actor, prompt, call):
        visits.append(actor)
        if len(visits) == 1:
            call("read")
            fix(call)
            assert call("send", to="D", message="复核用量")["accepted"]
        elif actor == "D":
            assert not call("deliver")["ok"]
            call("read")
            assert call("review", verdict="checked", note="用量一致")["ok"]
            assert call("send", to="C", message="用量一致")["accepted"]
        elif len(visits) == 3:
            # Delivery reuse is not read access for a different operation.
            assert not call("review", verdict="checked", note="核对说明")["ok"]
            assert not call("edit", path="", fields={"quantity": 21})["ok"]
            call("read")
            assert call("edit", path="", fields={"quantity": 21})["ok"]
            assert call("deliver")["errors"][0]["code"] == "review_outdated"
            assert not project.history("inventory")
            assert call("send", to="D", message="原始用量有修正，请复查")["ok"]
        else:
            assert "可直接" not in prompt
            assert "版本未变时交付可免重读" in prompt
            assert call("deliver")["accepted"]

    out = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=driver)
    assert visits == ["C", "D", "C", "D", "C"]
    receipt = out["receipt"]
    assert [r["same_revision"] for r in receipt["reviews"]] == [False, True]
    assert "unreviewed_reason" not in receipt
    assert project.version("inventory", "v1")["quantity"] == 21


@pytest.mark.parametrize("mode", ["unchanged", "stale", "unseen", "resume"])
def test_delivery_read_belongs_to_submitter_and_one_node_run(tmp_path, task, mode):
    project, spec = task
    project.edit(
        "inventory", spec["owner"], 1, [dict(op="replace", path="/quantity", value=20)]
    )
    visits = []

    def driver(actor, prompt, call):
        visits.append(actor)
        if len(visits) == 1:
            if mode == "unseen":
                assert call("read", input="other")["ok"]
            else:
                assert call("read")["revision"] == 2
            assert not call("send", to="A", message="请查", delivery_revision=2)["ok"]
            assert call("send", to="A", message="请检查")["ok"]
        elif actor == "A":
            call("read")
            if mode == "stale":
                assert call("edit", path="", fields={"quantity": 30})["ok"]
            if mode == "resume" and len(visits) == 2:
                assert call("pause", reason="需要补料")["ok"]
                return
            assert call("send", to="B", message="转交说明")["ok"]
        elif actor == "B":
            call("read")
            assert call("send", to="C", message="delivery_revision=3")["ok"]
        else:
            assert not call("deliver", delivery_revision=3)["ok"]
            result = call("deliver")
            if mode == "unchanged":
                assert result["accepted"]
                return
            assert not result["ok"] and not project.receipt(spec["owner"])
            assert call("read")["data"]["quantity"] == (30 if mode == "stale" else 20)
            assert call("deliver")["accepted"]

    out = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=driver)
    if mode == "resume":
        assert out["status"] == "waiting_input"
        spec["resume"] = True
        out = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=driver)
    assert out["status"] == "accepted"
    assert "reviews" not in out["receipt"]


def writer_for_test(project, spec, path):
    writer = Control(project, spec, "A", path)
    writer.call("read")
    return writer.call


def test_launch_scope_and_business_tools(tmp_path, task):
    project, spec = task
    c = Control(project, spec, "D", tmp_path)
    launch = launch_spec(tmp_path, c, tmp_path / "agent", tmp_path / "session", 1)
    assert set(launch.mcp_bindings) == {"harness_control"}
    assert launch.permission_policy.allowed_write_globs == []
    assert set(launch.permission_policy.allowed_tools) == {
        "mcp__harness_control__" + action
        for action in [
            "inspect_schema",
            "read",
            "validate",
            "pause",
            "send",
            "check_next",
        ]
    }
    assert "deliver" not in launch.turn_context["settle"]["nudge_text"]
    assert business_bindings(tmp_path, []) == {}
    plug = tmp_path / ".local/harness/tools/extra"
    plug.mkdir(parents=True)
    atomic_json(plug / ".mcp.json", {"mcpServers": {"extra": {"command": "example"}}})
    (plug / "harness.yaml").write_text(
        "servers:\n  extra:\n    readonly_tools: [find]\n"
    )
    assert set(business_bindings(tmp_path, ["extra.find"])) == {"extra"}
    for invalid in [
        "extra.write",
        "extra.*",
        "extra.find.extra",
        "harness_control.deliver",
    ]:
        with pytest.raises(ValueError):
            business_bindings(tmp_path, [invalid])


def test_read_grants_require_a_workspace_copy(tmp_path, task):
    local, spec = task
    spec["workspace"] = True
    project = Project(tmp_path, spec["project_id"], workspace=True)
    secret = local.path / "sources/F1/raw"
    secret.parent.mkdir(parents=True)
    secret.write_text("permanent copy")
    raw = project.path / "sources/F1/raw"
    raw.parent.mkdir(parents=True)
    raw.symlink_to(secret)
    for path, target in [(secret, project), (secret, local), (raw, project)]:
        spec["sources"] = [{"id": "F1", "name": "data", "path": str(path)}]
        with pytest.raises(ValueError, match="工作区"):
            launch_spec(
                tmp_path, Control(target, spec, "D", tmp_path), tmp_path, tmp_path, 1
            )


def test_database_queries_cannot_access_local_import_files():
    binding = business_bindings(ROOT, ["control_openlca.query_descriptors"])
    env = binding["control_openlca"].get("env", {})
    assert env["WORKFLOW_READ_GLOBS"] == env["WORKFLOW_WRITE_GLOBS"] == "[]"
    for operation in ("preflight_import_lci", "get_import_operation", "import_lci"):
        with pytest.raises(ValueError):
            business_bindings(ROOT, [f"control_openlca.{operation}"])


def test_real_stdio_control_reject_then_correct(tmp_path, task):
    """No model or external service. This starts the same local MCP process Pi uses."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    project, spec = task
    ctx = tmp_path / "context.json"
    atomic_json(ctx, {"root": str(tmp_path), "actor": "C", "spec": spec})
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backend.lca.control"],
        env={
            "LCA_TURN_CONTEXT": str(ctx),
            "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)]),
        },
    )

    async def check():
        async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as client:
            await client.initialize()
            names = {t.name for t in (await client.list_tools()).tools}
            assert "deliver" in names and "edit" in names
            assert not (await client.call_tool("read", {})).is_error
            assert (await client.call_tool("deliver", {})).is_error
            assert not (tmp_path / "accepted.json").exists()
            assert not (
                await client.call_tool(
                    "edit",
                    {"changes": [{"op": "replace", "path": "/quantity", "value": 20}]},
                )
            ).is_error
            assert not (await client.call_tool("check_next", {})).is_error
            out = await client.call_tool("deliver", {})
            assert not out.is_error
            assert out.content[0].type == "text"
            assert json.loads(out.content[0].text)["accepted"] is True

    asyncio.run(check())
    assert project.receipt(spec["owner"])["version"] == "v1"


def test_handoff_revision_is_carried_across_real_mcp_processes(
    tmp_path, task, monkeypatch
):
    """A fresh server each turn sees only its host-issued context."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from backend.lca import runtime

    _, spec = task
    spec["agents"]["D"]["review"] = True
    visits = []

    async def invoke(launch, calls):
        binding = launch.mcp_bindings["harness_control"]
        # The disposable project contains no installed source tree.
        env = {
            **binding["env"],
            "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)]),
        }
        params = StdioServerParameters(
            command=binding["command"], args=binding["args"], env=env
        )
        async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as client:
            await client.initialize()
            for name, args in calls:
                result = await client.call_tool(name, args)
                assert not result.is_error, result.content

    def role(root, control, prompt, transcript, sequence, *_):
        visits.append(control.actor)
        launch = launch_spec(root, control, control.turn, transcript, sequence)
        if sequence == 1:
            calls = [
                ("read", {}),
                ("edit", {"path": "", "fields": {"quantity": 12}}),
                ("check_next", {}),
                ("send", {"to": "D", "message": "请复核"}),
            ]
        elif sequence == 2:
            calls = [
                ("read", {}),
                ("review", {"verdict": "checked", "note": "读数一致"}),
                ("check_next", {}),
                ("send", {"to": "C", "message": "已核对"}),
            ]
        else:
            calls = [("check_next", {}), ("deliver", {})]
        asyncio.run(invoke(launch, calls))

    monkeypatch.setattr(runtime, "run_pi", role)
    out = run_node(tmp_path, spec, lambda e: None, lambda: False)
    assert visits == ["C", "D", "C"], out
    assert out["status"] == "accepted", out
    assert out["receipt"]["reviews"][0]["same_revision"]


@pytest.mark.skipif(not (ROOT / "node_modules/tsx").is_dir(), reason="requires npm ci")
def test_real_pi_loopback_repair(tmp_path, task, monkeypatch):
    """Use a local SSE fixture as the model. Pi, MCP, file I/O and the graph are real."""
    import hashlib
    import re
    import shutil
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from pypdf import PdfWriter

    import backend.lca.pi as adapter
    from backend.lca.definitions import Catalog
    from backend.pi_client.process import PiRuntimeClient

    local, spec = task
    spec["workspace"] = True
    project = Project(tmp_path, spec["project_id"], workspace=True)
    atomic_json(
        project.path / ".run.json",
        {
            "run_id": spec["run_id"],
            "output": spec["key"],
            "version": "v1",
            "revision": 0,
        },
    )
    project.start(spec["key"], spec["owner"], {"quantity": "20 kg"})
    raw = project.path / "sources/F1/raw"
    raw.parent.mkdir(parents=True)
    raw.write_text("permitted evidence" + " x " * 200 + " end of long response")
    hidden = local.path / "sources/F2/raw"
    hidden.parent.mkdir(parents=True)
    hidden.write_text("unselected evidence")
    outside = tmp_path / "private.txt"
    outside.write_text("outside evidence")
    spec["sources"] = [{"id": "F1", "name": "notes.txt", "path": str(raw)}]
    pdf_path = project.path / "sources/F3/raw"
    pdf_path.parent.mkdir(parents=True)
    writer = PdfWriter()
    writer.add_blank_page(width=240, height=180)
    writer.write(pdf_path)
    spec["sources"].append(
        {
            "id": "F3",
            "name": "paper.pdf",
            "path": str(pdf_path),
            "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
        }
    )
    spec["agents"]["C"]["tools"] = [
        "file_reader.pdf_read",
        "file_reader.pdf_render",
        "calculation.evaluate",
        "calculation.convert",
    ]
    # Start the actual search MCP for discovery only. Never call a live database.
    shutil.copytree(ROOT / "harness", tmp_path / "harness")
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "config.toml").touch()
    search = Catalog(tmp_path).nodes["mapping"].agents["search"].tools
    addon = tmp_path / ".local/harness/tools/extra"
    addon.mkdir(parents=True)
    (addon / "server.py").write_text(
        "from mcp.server import MCPServer\n"
        'app = MCPServer("extra")\n'
        '@app.tool()\ndef lookup() -> str:\n    return "local result"\n'
        '@app.tool()\ndef reset() -> str:\n    return "write tool"\n'
        "app.run()\n"
    )
    atomic_json(
        addon / ".mcp.json",
        {
            "mcpServers": {
                "extra": {"command": sys.executable, "args": [str(addon / "server.py")]}
            }
        },
    )
    (addon / "harness.yaml").write_text(
        "servers:\n  extra:\n    readonly_tools: [lookup]\n    write_tools: [reset]\n"
    )
    spec["agents"]["A"].update(
        model="vision",
        contacts=["C"],
        tools=[*search, "extra.lookup", "file_reader.pdf_render"],
    )
    turns = []
    ctl = "mcp__harness_control__"
    crop = {"source": "S2", "page": 1, "region": [0.1, 0.1, 0.5, 0.5]}

    def use_portion(previous):
        # 6666.7 * 3 would give 20000.1. Use the ID seen by the model, never
        # the receipt file or the rounded quantity in the preceding message.
        return {
            "expression": "portion * count",
            "inputs": [
                {"name": "portion", "calculation_id": previous["calculation_id"]},
                {"name": "count", "quantity": 3, "unit": "1"},
            ],
            "unit": "g",
        }

    calls = [
        (ctl + "read", {"source": "S1"}),
        (ctl + "read", {"source": "F2"}),
        ("mcp__file_reader__pdf_read", {"source": "S2", "page": 1}),
        ("mcp__file_reader__pdf_render", crop),
        (ctl + "check_next", {}),
        (ctl + "send", {"to": "A", "message": "["}),
        (ctl + "check_next", {}),
        (ctl + "send", {"to": "A", "message": "核对原始资料"}),
        ("mcp__extra__lookup", {}),
        ("mcp__file_reader__pdf_render", crop),
        (ctl + "check_next", {}),
        (ctl + "send", {"to": "C", "message": "请处理计量单位"}),
        (ctl + "read", {}),
        (ctl + "check_next", {}),
        (ctl + "deliver", {}),
        (
            "mcp__calculation__evaluate",
            {
                "expression": "total / parts",
                "values": {"total": 20000, "parts": 3},
                "places": 1,
                "unit": "g",
            },
        ),
        ("mcp__calculation__evaluate", use_portion),
        (
            "mcp__calculation__convert",
            lambda prev: {
                "quantity": prev["quantity"],
                "from_unit": prev["unit"],
                "to_unit": "kg",
            },
        ),
        (
            ctl + "edit",
            lambda prev: {
                "changes": [
                    {"op": "replace", "path": "/quantity", "value": prev["quantity"]}
                ]
            },
        ),
        (ctl + "check_next", {}),
        (ctl + "deliver", {}),
    ]

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            sequence = len(turns)
            turns.append(body)
            name, args = calls[min(sequence, len(calls) - 1)]
            if callable(args):
                args = args(json.loads(body["messages"][-1]["content"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            delta = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "index": 0,
                        "id": f"call_{sequence}",
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(args),
                        },
                    }
                ],
            }
            for content, finish in ((delta, None), ({}, "tool_calls")):
                packet = {
                    "id": f"fixture-{sequence}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "fixture",
                    "choices": [
                        {"index": 0, "delta": content, "finish_reason": finish}
                    ],
                }
                self.wfile.write(("data: " + json.dumps(packet) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    # Isolated model catalog, API endpoint and auth directory, never the shared runtime.
    monkeypatch.setenv("PI_RUNTIME_MOCK", "0")
    monkeypatch.setenv("PI_MCP_CREATE_ATTEMPTS", "1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    (tmp_path / "src").symlink_to(ROOT / "src", target_is_directory=True)
    runtime = PiRuntimeClient(ROOT, private=True)
    monkeypatch.setattr(adapter, "shared_runtime", lambda root: runtime)
    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            # Only A's local model declares image support. C is text-only.
            endpoint = f"http://127.0.0.1:{server.server_port}/v1"
            atomic_json(
                tmp_path / ".local/credentials/pi-models.json",
                {
                    "providers": {
                        "loopback": {
                            "baseUrl": endpoint,
                            "api": "openai-completions",
                            "apiKey": "local",
                            "models": [{"id": "vision", "input": ["text", "image"]}],
                        }
                    }
                },
            )
            atomic_json(
                tmp_path / ".local/model_profiles.json",
                {
                    "fixture": {
                        "provider": "loopback",
                        "api_type": "openai-completions",
                        "base_url": endpoint,
                        "model_id": "fixture",
                    },
                    "vision": {"provider": "loopback", "model_id": "vision"},
                },
            )
            spec["agents"]["C"]["model"] = "fixture"
            events = []
            result = run_node(tmp_path, spec, events.append, lambda: False)
        finally:
            runtime.close()
            server.shutdown()
    assert result["status"] == "accepted", result
    assert len(turns) == len(calls)
    assert "permitted evidence" in str(turns[1])
    assert "unselected evidence" not in str(turns)
    assert "outside evidence" not in str(turns)
    assert "permitted evidence" not in str(turns[8])
    assert "local result" in str(turns[9])
    assert "data:image/jpeg;base64," in str(turns[10]["messages"])
    assert "permitted evidence" in str(turns[12])  # C's own transcript was restored.
    assert "data:image/" not in str(turns[12]["messages"])
    assert "/quantity" in turns[15]["messages"][-1]["content"]
    actions = [e for e in events if e["event"] == "tool_call"]
    results = [e for e in events if e["event"] == "tool_result"]
    assert [e["tool"] for e in actions] == [c[0] for c in calls]
    assert [e["tool"] for e in events if e["event"] == "tool"] == [c[0] for c in calls]
    assert [e["call_id"] for e in actions] == [e["call_id"] for e in results]
    assert len({e["call_id"] for e in actions}) == len(calls)
    assert all(e["_archive_only"] and e["turn_id"] for e in [*actions, *results])
    assert "end of long response" in results[0]["result"]["text"]
    assert not results[1]["ok"] and results[2]["ok"]
    assert results[2]["result"]["id"] == "F3" and results[2]["result"]["page"] == 1
    assert "Received arguments:" not in str(turns[2]["messages"][-1])
    assert "%PDF-" not in str(events)
    assert str(raw) not in str(turns)
    assert not results[3]["ok"] and "图片输入能力" in str(results[3]["result"])
    assert not results[5]["ok"] and results[7]["result"] == {
        "ok": True,
        "accepted": True,
    }
    assert [e["message"] for e in events if e["event"] == "send"] == [
        "核对原始资料",
        "请处理计量单位",
    ]

    assert results[8]["agent"] == "A" and results[8]["result"] == "local result"
    assert results[9]["ok"] and actions[9]["args"] == crop
    metadata, attachment = results[9]["result"]
    assert metadata["region_ref"] == "F3#p.1@0.1,0.1,0.5,0.5"
    assert attachment == {"type": "image", "omitted": True}
    assert (
        not results[14]["ok"]
        and results[14]["result"]["errors"][0]["path"] == "/quantity"
    )
    store = project.path / "runs" / spec["run_id"] / "calculations"
    assert str(store) not in str(turns)
    assert not (local.path / "runs" / spec["run_id"] / "calculations").exists()
    exposed = {t["function"]["name"]: t["function"] for t in turns[15]["tools"]}
    params = exposed["mcp__calculation__evaluate"]["parameters"]
    assert set(params["required"]) == {"expression", "unit"}
    assert {"values", "inputs"} <= params["properties"].keys()
    assert actions[15]["args"] == calls[15][1]
    for i, value, unit, exact in [
        (15, 20000 / 3, "g", "20000/3"),
        (16, 20000, "g", "20000"),
        (17, 20, "kg", "20"),
    ]:
        assert results[i]["ok"]
        answer = results[i]["result"]
        assert (answer["quantity"], answer["unit"], answer["exact"]) == (
            value,
            unit,
            exact,
        )
        assert answer["formula"] and answer["inputs"]
        assert json.loads(turns[i + 1]["messages"][-1]["content"]) == answer
        receipt_id = answer["calculation_id"]
        assert re.fullmatch(r"calc_[0-9a-f]{24}", receipt_id)
        assert json.loads((store / f"{receipt_id}.json").read_bytes()) == answer
    assert len(list(store.glob("*.json"))) == 3
    first_id = results[15]["result"]["calculation_id"]
    assert actions[16]["args"]["inputs"][0] == {
        "name": "portion",
        "calculation_id": first_id,
    }
    assert results[16]["result"]["inputs"][0]["calculation_id"] == first_id
    assert actions[-3]["args"]["changes"][0]["value"] == 20
    assert results[-1]["ok"] and results[-1]["result"]["receipt"]["version"] == "v1"
    starts = [e for e in events if e["event"] == "model_start"]
    ends = [e for e in events if e["event"] == "model_end"]
    assert [e["agent"] for e in starts] == ["C", "A", "C"]
    assert all(e["provider"] == "loopback" for e in starts)
    assert [e["model"] for e in starts] == ["fixture", "vision", "fixture"]
    assert sum(e["tool_calls"] for e in ends) == len(calls)
    assert all(not e["pending_calls"] and "output_tokens" in e for e in ends)
    assert not (tmp_path / ".local/runs").exists()
    assert not list(project.path.rglob("lca-pi-*"))
    assert project.version("inventory", "v1")["quantity"] == 20
    common = {
        *(
            ctl + t
            for t in (
                "read",
                "edit",
                "send",
                "inspect_schema",
                "validate",
                "pause",
                "check_next",
            )
        ),
    }
    for i, body in enumerate(turns):
        if i in (8, 9, 10, 11):
            wanted = (
                common
                | {"mcp__extra__lookup", "mcp__file_reader__pdf_render"}
                | {"mcp__" + t.replace(".", "__") for t in search}
            )
        else:
            wanted = common | {
                ctl + "deliver",
                "mcp__file_reader__pdf_read",
                "mcp__file_reader__pdf_render",
                "mcp__calculation__evaluate",
                "mcp__calculation__convert",
            }
        assert {t["function"]["name"] for t in body["tools"]} == wanted


def test_review_is_attributed_without_granting_write_or_delivery(tmp_path, task):
    project, spec = task
    spec["agents"]["D"]["review"] = True
    project.edit(
        "inventory",
        spec["owner"],
        1,
        [{"op": "add", "path": "/data", "value": {"items": [{"id": "R7"}]}}],
    )
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    writer = Control(project, spec, "C", tmp_path / "a")
    reader = Control(project, spec, "D", tmp_path / "b")
    args = dict(verdict="uncertain", note="请核对原表", item_ids=["R7"])
    assert not reader.call("review", **args)["ok"]
    assert not writer.call("review", **args)["ok"]
    assert not reader.call("deliver")["ok"]
    first = reader.call("read")
    assert not reader.call("review", actor="editor", **args)["ok"]
    assert not reader.call(
        "review", verdict="checked", note="原文确认", item_ids=["fake"]
    )["ok"]
    record = reader.call("review", **args)["review"]
    assert record["actor"] == "D" and record["revision"] == first["revision"]
    assert reader.call("read") == first
    writer.call("read")
    fix(writer.call)
    assert not reader.call("review", **args)["ok"]
    reader.call("read")
    assert reader.call("review", verdict="checked", note="单位已复查")["ok"]
    writer.call("check_next")
    result = writer.call("deliver")["receipt"]
    assert [r["same_revision"] for r in result["reviews"]] == [False, True]
    assert result["reviews"][1]["digest"] == result["digest"]
    assert project.history("inventory")[0]["reviews"] == result["reviews"]


def test_long_utf8_inputs_and_current_are_lossless_by_bytes(tmp_path, task):
    from backend.lca.pages import BUDGET, encode

    project, spec = task
    rows = [{"id": f"R{i}", "text": '混合\\\n"㎥🧪' * 270} for i in range(17)]
    data = {"data": {"items": rows}, "notes": "合计" * 500}
    spec["inputs"]["inventory"] = data
    p = Control(project, spec, "C", tmp_path)
    p.call("read")
    p.call("edit", changes=[{"op": "replace", "path": "", "value": data}])
    for options in ({}, {"input": "inventory"}):
        assert p.call("read", **options, index=True)["item_ids"] == [
            r["id"] for r in rows
        ]
        assert p.call("read", **options, item_ids=["R8"])["items"] == [rows[8]]
        assert not p.call("read", **options, item_ids=["R70"])["ok"]
        r = p.call("read", **options)
        assembled = ""
        while True:
            assert len(encode(r).encode()) <= BUDGET
            assert r["offset"] == len(assembled)
            assembled += r["text"]
            if not r["has_more"]:
                break
            assert r["next_offset"] == len(assembled)
            r = p.call("read", **options, offset=r["next_offset"], limit=64000)
        assert json.loads(assembled) == data and r["next_offset"] is None
    assert not p.call("read", offset=30, revision=1)["ok"]
    assert not p.call("read", offset=len(assembled) + 1)["ok"]
    assert not p.call("read", source="S1", item_ids=["R1"])["ok"]


def test_read_alias_message_and_utf8_journal(tmp_path, task):
    from backend.lca.journal import Journal
    from backend.lca.pages import BUDGET, encode

    project, spec = task
    raw = tmp_path / "long"
    raw.write_text("水量測試🚀" * 9000, encoding="utf-8")
    sid = "s-fcbbfad672b4"
    spec["sources"] = [dict(name="notes", id=sid, path=str(raw))]
    c = Control(project, spec, "C", tmp_path)
    assert "S1" in c.call("read", source="s")["error"]
    assert not c.call("read", input="f")["ok"]
    first = c.call("read", source="S1", limit=64000)
    assert first["id"] == sid and len(encode(first).encode()) <= BUDGET
    assert first == c.call("read", source=sid)
    assert first["has_more"]
    for bad in ("[", "… ", "??", "  ", "s"):
        assert not c.call("send", to="A", message=bad)["ok"]
        assert not c.submission.exists()
    c.call("check_next")
    assert c.call("send", to="A", message="[复核] 请检查用水量")["ok"]
    x = "水\x85量\u2029表\u2028"
    j = Journal(tmp_path, "sample", "fg")
    j.append("turn", message=x)
    lines = j.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["message"] == x


def test_only_inspection_role_gets_current_run_provider_directory(tmp_path, task):
    import shutil

    _, spec = task
    shutil.copytree(ROOT / "harness", tmp_path / "harness")
    project = Project(tmp_path, "test", workspace=True)
    spec["workspace"] = True
    for operation in ("health_check", "inspect_provider"):
        spec["agents"]["A"]["tools"] = [f"control_openlca.{operation}"]
        control = Control(project, spec, "A", tmp_path)
        launch = launch_spec(
            tmp_path, control, tmp_path / "agent", tmp_path / "session", 1
        )
        env = launch.mcp_bindings["control_openlca"]["env"]
        if operation == "health_check":
            assert "HARNESS_PROVIDER_DIR" not in env
        else:
            folder = Path(env["HARNESS_PROVIDER_DIR"])
            assert folder == project.path / "runs" / spec["run_id"] / "providers"
            assert folder.is_dir()
            assert (
                "HARNESS_PROVIDER_DIR"
                not in launch.mcp_bindings["harness_control"]["env"]
            )
