"""Real JSON work context, atomic submit publication and archived host recheck."""
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from backend.workflow import layout
from backend.workflow.config import load_node, load_spec
from backend.workflow.submit_archive import archive_submit
from harness.tools.mcp.submit import main as submit
from harness.tools.shared.spec_runtime.binding import binding_document
from harness.tools.shared.spec_runtime.submit_tool import document_to_binding
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate
from harness.tools.shared.spec_runtime.work_context import build_work_context

ROOT = Path(__file__).resolve().parents[4]
EXT = "src/tests/fixtures/workflows/ext/nodes/ext-node.yaml"
EXT_ROOT = Path("src/tests/fixtures/spec_roots/ext")


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "harness/specs", root / "harness/specs")
    for pkg in ("literature-search", "calc-result"):
        shutil.copytree(ROOT / EXT_ROOT / pkg, root / "harness/specs" / pkg)
    ws = root / "workspace"
    live = ws / "runs/n/a/submit.json"
    wc_path = tmp_path / "work_context.json"
    doc_path = tmp_path / "spec_binding.json"
    monkeypatch.setenv("WORKFLOW_REPO_ROOT", str(root))
    monkeypatch.setenv("WORKFLOW_WORK_CONTEXT", str(wc_path))
    monkeypatch.setenv("WORKFLOW_SUBMIT_FILE", str(live))
    monkeypatch.setattr(submit, "_BINDING_PATH", str(doc_path))
    monkeypatch.setenv("WORKFLOW_SPEC_BINDING_FILE", str(doc_path))

    def prepare(package, route, *, forbidden=()):
        from backend.workflow.config import Edge

        node = load_node(ROOT, EXT)
        for key, ag in node.agents.items():
            spec = node.spec_binding(ROOT, key)
            ag.spec = "harness/specs/" + spec.id
        agent = "literature-searcher"
        node.agents[agent].spec = "harness/specs/" + package
        node.flow.edges = [Edge.model_validate({"from": agent, "to": "orchestrator", "when": route})]
        if package == "review-verdict":
            target = ws / "artifacts/ext/summary.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("review target")
        if package == "literature-search":
            area = layout.results_area_dir(ws, node.id, agent, node)
            area.mkdir(parents=True, exist_ok=True)
            (area / "result.json").write_text('{"query":"q","hits":[]}')
        if forbidden:
            manifest = root / "harness/specs" / package / "spec.yaml"
            data = yaml.safe_load(manifest.read_text())
            data["submit"]["outcomes"][route]["forbidden"] = list(forbidden)
            manifest.write_text(yaml.safe_dump(data))
        doc = binding_document(root, node, agent)
        specs = {p.spec: load_spec(root, p.spec) for p in node.produces}
        wc = json.loads(json.dumps(build_work_context(root, ws, node, agent, specs=specs,
                                                      round_no=1, binding_doc=doc)))
        # Both JSON-supplied paths lead to an inert copy missing checks.
        fake = ws / "forged" / "harness/specs" / package
        shutil.copytree(root / "harness/specs" / package, fake, ignore=shutil.ignore_patterns("checks"))
        doc["spec"]["path"] = str(fake)
        wc["repo_root"] = str(ws / "forged")
        doc_path.write_text(json.dumps(doc))
        wc_path.write_text(json.dumps(wc))
        return root, live, doc, wc
    return prepare


@pytest.mark.parametrize("package,route,good,bad,code", [
    ("orchestrate", "assign_executor", {"task": {"goal": "work"}}, {"task": {"goal": ""}}, "task_malformed"),
    ("orchestrate", "assign_searcher", {"task": {"goal": "search"}}, {"task": {"goal": ""}}, "task_malformed"),
    ("exec-handoff", "done", {"summary": "ok", "handoff": "next"}, {"handoff": "  "}, "handoff_malformed"),
    ("literature-search", "report", {"summary": "ok", "result_path": "result.json"}, {"summary": "  "}, "summary_missing"),
    ("review-verdict", "approve", {}, {}, "review_digest_mismatch"),
])
def test_tool_accept_archive_host_recheck(prepared, package, route, good, bad, code):
    root, live, doc, wc = prepared(package, route)
    binding = document_to_binding(root, doc)
    valid = {binding.route_field: route, **good}
    assert submit._accept(valid)["accepted"]
    arch = archive_submit(live.parent, 1, {}, live=live)
    envelope = json.loads(arch.read_text())
    assert {"submitted_at", "spec_id", "protocol", "binding_hash"} <= envelope.keys()
    assert evaluate(binding, envelope, wc, mode="host", repo_root=root).ok
    assert not evaluate(binding, {**envelope, "undeclared": None}, wc, mode="host", repo_root=root).ok
    if package == "review-verdict":
        (root / "workspace/artifacts/ext/summary.md").write_text("changed since review began")
    failed = evaluate(binding, {**envelope, **bad}, wc, mode="host", repo_root=root)
    tool = evaluate(binding, {**valid, **bad}, wc, mode="tool", repo_root=root)
    assert code in {f.code for f in failed.findings} == {f.code for f in tool.findings}
    rejected = submit._accept({**valid, **bad})
    assert not rejected["accepted"] and not live.exists()
    assert tool.findings[0].msg in rejected["errors"]


@pytest.mark.parametrize("fault", ["missing_root", "missing_spec", "format", "missing_check", "symlink_check"])
def test_fail_closed(prepared, monkeypatch, fault, tmp_path):
    root, live, doc, wc = prepared("exec-handoff", "done")
    package = root / "harness/specs/exec-handoff"
    binding = document_to_binding(root, doc)
    check = package / "checks/handoff.py"
    if fault == "missing_root":
        monkeypatch.delenv("WORKFLOW_REPO_ROOT")
    elif fault == "missing_spec":
        package.rename(package.with_name("removed"))
    elif fault == "format":
        manifest = package / "spec.yaml"
        manifest.write_text(manifest.read_text().replace("spec-package/v1", "unknown"))
    elif fault == "missing_check":
        check.unlink()
    else:
        outside = tmp_path / "outside.py"
        check.rename(outside)
        check.symlink_to(outside)
    payload = {"status": "done", "summary": "ok"}
    assert not submit._accept(payload)["accepted"] and not live.exists()
    decision = evaluate(binding, payload, wc, mode="host", repo_root=None if fault == "missing_root" else root)
    assert not decision.ok and decision.findings


def _submit_via_stdio(root, live, doc, env, attempts):
    tool_errors = []
    env = {key: env[key] for key in ("WORKFLOW_REPO_ROOT", "WORKFLOW_WORK_CONTEXT",
                                             "WORKFLOW_SPEC_BINDING_FILE", "WORKFLOW_SUBMIT_FILE")}
    env.update(PYTHONPATH=os.pathsep.join(map(str, (ROOT, ROOT / "src"))), OPENLCA_IPC_PORT="1")
    async def call():
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(ROOT / "harness/tools/mcp/submit/main.py"),
            cwd=root, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )

        async def send(method, params, request_id=None):
            message = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                message["id"] = request_id
            process.stdin.write(json.dumps(message).encode() + b"\n")
            await process.stdin.drain()
            if request_id is not None:
                line = await asyncio.wait_for(process.stdout.readline(), timeout=10)
                assert line, f"MCP server closed during {method}"
                reply = json.loads(line)
                assert reply["id"] == request_id and "error" not in reply, reply
                return reply["result"]

        try:
            await send("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "fixture", "version": "1"}}, 1)
            await send("notifications/initialized", {})
            tools = await send("tools/list", {}, 2)
            assert tools["tools"][0]["inputSchema"] == doc["tool"]["input_schema"]
            for request_id, (payload, accepted) in enumerate(attempts, start=3):
                response = await send("tools/call", {
                    "name": "submit", "arguments": payload,
                }, request_id)
                receipt = json.loads(response["content"][0]["text"])
                assert receipt["accepted"] is accepted
                assert live.is_file() is accepted
                if not accepted:
                    tool_errors.append(receipt["errors"])
        finally:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError:
                process.kill()
                await process.wait()

    asyncio.run(call())
    return tool_errors


@pytest.mark.parametrize("package,route,good,bad,forbidden", [
    ("orchestrate", "assign_searcher", {"task": {"goal": "find literature"}}, [{"task": {"goal": ""}}], ()),
    *[("exec-handoff", "done", {"summary": "ok", "handoff": empty}, [{"undeclared": None}, {"summary": ""}], ())
      for empty in ("", None, [])],
    ("exec-handoff", "done", {"summary": "ok"}, [{"reason": ""}], ("reason",)),
], ids=["original-task", "optional-empty-string", "optional-null", "optional-empty-list", "forbidden-empty"])
def test_bound_mcp_stdio_round_trip(prepared, package, route, good, bad, forbidden):
    root, live, doc, wc = prepared(package, route, forbidden=forbidden)
    binding = document_to_binding(root, doc)
    valid = {binding.route_field: route, **good}
    attempts = [({**valid, **fields}, False) for fields in bad]
    attempts.append((valid, True))
    tool_errors = _submit_via_stdio(root, live, doc, os.environ, attempts)
    archive = archive_submit(live.parent, 1, {}, live=live)
    envelope = json.loads(archive.read_text())
    assert envelope["protocol"] == 3
    for key, value in valid.items():
        if key == "handoff" and value in ("", None, []):
            assert key not in envelope
        else:
            assert envelope[key] == value
    assert evaluate(binding, envelope, wc, mode="host", repo_root=root).ok
    for fields, errors in zip(bad, tool_errors, strict=True):
        denied = evaluate(binding, {**envelope, **fields}, wc, mode="host", repo_root=root)
        assert not denied.ok and errors == [f.msg for f in denied.findings]


@pytest.mark.parametrize("agent,fields,empty_key,next_agent", [
    ("orchestrator", {"status": "assign_executor", "task": {"goal": "work"}}, "artifacts", "executor"),
    ("reviewer", {"verdict": "approve"}, "issues", "orchestrator"),
])
@pytest.mark.parametrize("archive_case", ["fresh", "replay", "undeclared"])
def test_graph_consumes_bound_stdio_archive(tmp_path, monkeypatch, agent, fields, empty_key, next_agent, archive_case):
    from backend.core.contracts.session_launch_spec import ModelProfile
    from backend.workflow.events import EventLog
    from backend.workflow.node_graph import NodeContext, NodeGraph
    from backend.workflow.pi_driver import PiDriver
    from backend.workflow.turn import TurnResult
    from harness.tools.shared.spec_runtime.digest import outputs_digest

    root = tmp_path / "repo"
    monkeypatch.setenv("HARNESS_WORK_SERVER", "legacy_submit")
    shutil.copytree(ROOT / "harness/tools/mcp/harness_work", root / "harness/tools/mcp/harness_work")
    shutil.copytree(ROOT / "harness/specs", root / "harness/specs")
    node = load_node(ROOT, "src/tests/fixtures/workflows/trio/harness/workflows/nodes/fixture-trio.yaml")
    specs = {p.spec: load_spec(root, p.spec) for p in node.produces}
    ws = root / "workspace"
    target = layout.produce_target(ws, node, node.produces[0].path)
    target.parent.mkdir(parents=True)
    target.write_text("review target")
    launcher = PiDriver(root, ModelProfile("p", "x", "m"), runtime=object())

    class Driver:
        def run_turn(self, req):
            launch, live = launcher.launch_spec(req)
            env = launch.mcp_bindings["submit"]["env"]
            doc = json.loads(Path(env["WORKFLOW_SPEC_BINDING_FILE"]).read_text())
            payload = {**fields, empty_key: None}
            _submit_via_stdio(root, live, doc, env, [(payload, True)])
            envelope = json.loads(live.read_text())
            assert envelope["protocol"] == 3 and empty_key not in envelope
            archive = archive_submit(live.parent, req.attempt, {}, live=live)
            assert json.loads(archive.read_text()) == envelope
            if archive_case != "fresh":
                envelope[empty_key] = None  # replay the pre-normalization disk format
                if archive_case == "undeclared":
                    envelope["undeclared"] = None
                archive.write_text(json.dumps(envelope))
            return TurnResult(submit_path=archive)

    events = EventLog(ws)
    ctx = NodeContext(ws, "bound-archive", Driver(), lambda *_: "fixture", specs, events,
                      lambda _: [], repo_root=root)
    state = {"review": {"status": "pending", "mode": "review", "target_digest": outputs_digest(ws, node, specs)}}
    turn = NodeGraph(node, ctx)._agent_fn(agent)(state)
    submitted = [e for e in events.read() if e["kind"] == "submit"]
    if archive_case == "undeclared":
        assert turn["outcome"]["kind"] == "failed" and "undeclared" in turn["outcome"]["reason"]
        assert not submitted
        assert any(e["kind"] == "submit_rejected" and e["by"] == "host" for e in events.read())
    else:
        assert turn["next"] == next_agent and turn["last"][agent] == fields
        assert turn["history"] == [{"agent": agent, "attempt": 1, **fields}]
        event, = submitted
        route = "verdict" if agent == "reviewer" else "status"
        assert event[route] == fields[route] and empty_key not in event
        if agent == "reviewer":
            assert turn["review"]["status"] == "approved"


def test_review_missing_output_rejected_on_both_sides(prepared):
    root, live, doc, wc = prepared("review-verdict", "approve")
    (root / "workspace/artifacts/ext/summary.md").unlink()
    payload = {"verdict": "approve"}
    assert not submit._accept(payload)["accepted"] and not live.exists()
    host = evaluate(document_to_binding(root, doc), payload, wc, repo_root=root)
    assert "produce_invalid" in {f.code for f in host.findings}


def test_warning_and_revision_filter_keep_tool_host_in_agreement(prepared):
    root, live, doc, wc = prepared("exec-handoff", "done")
    manifest = root / "harness/specs/exec-handoff/spec.yaml"
    manifest.write_text(manifest.read_text().replace("severity: block", "severity: warn\n    when: {node_rev_gt: 0}"))
    binding = document_to_binding(root, doc)
    payload = {"status": "done", "summary": "ok", "handoff": " "}
    assert not evaluate(binding, payload, wc, repo_root=root).findings
    wc["node_rev"] = 1
    Path(os.environ["WORKFLOW_WORK_CONTEXT"]).write_text(json.dumps(wc))
    assert submit._accept(payload)["accepted"]
    arch = archive_submit(live.parent, 1, {}, live=live)
    decision = evaluate(binding, json.loads(arch.read_text()), wc, repo_root=root)
    assert decision.ok and [(f.code, f.severity) for f in decision.findings] == [("handoff_malformed", "warn")]


@pytest.mark.parametrize("mode", ["host", "tool"])
def test_explicit_evaluation_requires_root_even_without_file_checks(prepared, mode):
    root, _, doc, _ = prepared("exec-handoff", "done")
    binding = document_to_binding(root, doc)
    decision = evaluate(binding, {"status": "done", "summary": "ok"}, {}, mode=mode, check_files=False)
    assert not decision.ok
    assert any("missing trusted repository root" in f.msg for f in decision.findings)
