"""P6 extension drill: spec_roots + fixture YAML only (no core monkeypatch)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend.workflow.config import load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.inject import Injector
from backend.workflow import layout
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.turn import TurnRequest, TurnResult
from harness.tools.shared.spec_runtime.binding import ALL_ARTIFACT_OUTCOMES, binding_out_edges, compile_binding
from tests.t_workflow.conftest import REPO
from tests.t_workflow.fake_driver import FakeDriver

EXT_NODE = "src/tests/fixtures/workflows/ext/nodes/ext-node.yaml"


def test_default_orchestrate_binding_unchanged():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    binding = compile_binding(spec, ALL_ARTIFACT_OUTCOMES, root=REPO)
    enum = binding.input_schema["properties"]["status"]["enum"]
    assert enum == sorted(binding.outcomes.keys())
    assert "assign_searcher" not in enum


def test_orchestrator_auto_claims_extension_assigns():
    node = load_node(REPO, EXT_NODE)
    spec = node.spec_binding(REPO, "orchestrator")
    edges = binding_out_edges(node, "orchestrator", spec)
    binding = compile_binding(spec, edges, root=REPO)
    enum = binding.input_schema["properties"]["status"]["enum"]
    assert "assign_searcher" in enum and "assign_calculator" in enum


def test_fresh_spec_in_tmp_root(tmp_path: Path):
    pkg = REPO / "src/tests/fixtures/spec_roots/ext/literature-search"
    mini = tmp_path / "mini"
    fresh = mini / "specs" / "fresh-search"
    shutil.copytree(pkg, fresh)
    text = (fresh / "spec.yaml").read_text(encoding="utf-8").replace("literature-search", "fresh-search")
    (fresh / "spec.yaml").write_text(text, encoding="utf-8")
    spec = load_spec(mini, "specs/fresh-search")
    assert spec.id == "fresh-search"
    assert spec.form == "results"


@pytest.fixture
def ext_workspace(tmp_path: Path):
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    return ws


@pytest.fixture
def ext_repo(tmp_path):
    root = tmp_path / "repo"
    for folder in ("harness/tools/mcp/harness_work", "harness/specs", "harness/workflows/agents", "harness/rules",
                   "src/tests/fixtures/workflows/ext", "src/tests/fixtures/spec_roots/ext"):
        shutil.copytree(REPO / folder, root / folder)
    return root


class _ExtDriver(FakeDriver):
    """Scripted extension node without LLM."""

    def __init__(self):
        super().__init__()
        self._orch = iter(
            [
                {"status": "assign_searcher", "summary": "派搜索", "task": {"goal": "找文献"}},
                {"status": "assign_calculator", "summary": "派计算", "task": {"goal": "算结果"}},
                {"status": "done", "summary": "收工", "artifacts": ["ext/summary.md"]},
            ]
        )

    def run_turn(self, req: TurnRequest) -> TurnResult:
        from backend.workflow import layout

        self.reqs.append(req)
        if req.agent == "literature-searcher":
            area = layout.results_area_dir(req.workspace, req.node.id, req.agent, req.node)
            area.mkdir(parents=True, exist_ok=True)
            res = area / "literature.json"
            res.write_text(json.dumps({"query": "co2", "hits": [{"title": "a"}]}), encoding="utf-8")
            submit = {"status": "report", "summary": "搜索完成", "result_path": "literature.json"}
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        if req.agent == "calculator":
            area = layout.results_area_dir(req.workspace, req.node.id, req.agent, req.node)
            area.mkdir(parents=True, exist_ok=True)
            res = area / "calc.json"
            res.write_text(json.dumps({"value": 42}), encoding="utf-8")
            submit = {"status": "report", "summary": "计算完成", "result_path": "calc.json"}
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        if req.agent == "orchestrator":
            submit = next(self._orch)
            if submit.get("status") == "done":
                target = req.workspace / "artifacts" / "ext" / "summary.md"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("extension drill ok\n", encoding="utf-8")
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        return super().run_turn(req)


def test_extension_drill_passes(ext_workspace: Path, ext_repo, monkeypatch):
    monkeypatch.setattr(layout, "_EXTRA_SPEC_SCAN_DIRS", [Path("src/tests/fixtures/spec_roots/ext")])
    node = load_node(REPO, EXT_NODE)
    specs = {
        "harness/specs/orchestrate": load_spec(REPO, "harness/specs/orchestrate"),
        "harness/specs/paragraph.yaml": load_spec(REPO, "harness/specs/paragraph.yaml"),
        "src/tests/fixtures/spec_roots/ext/literature-search": load_spec(
            REPO, "src/tests/fixtures/spec_roots/ext/literature-search"
        ),
        "src/tests/fixtures/spec_roots/ext/calc-result": load_spec(REPO, "src/tests/fixtures/spec_roots/ext/calc-result"),
    }
    driver = _ExtDriver()
    pb = Injector(ext_repo, workspace=ext_workspace)
    ctx = NodeContext(
        workspace=ext_workspace,
        run_id="ext-drill",
        driver=driver,
        prompt_builder=pb,
        specs=specs,
        events=EventLog(ext_workspace),
        host_checks=lambda _n: [],
    )
    graph = NodeGraph(node, ctx)
    final = {}
    invoke = graph.graph.invoke

    def capture_final(*args, **kwargs):
        state = invoke(*args, **kwargs)
        final.update(state)
        return state

    monkeypatch.setattr(graph.graph, "invoke", capture_final)
    out = graph.run()
    assert out.kind == "passed"
    assert [(r.agent, r.attempt) for r in driver.reqs] == [
        ("orchestrator", 1), ("literature-searcher", 1), ("orchestrator", 2),
        ("calculator", 1), ("orchestrator", 3),
    ]
    prompts = [r.prompt for r in driver.reqs]
    for i in (0, 1, 3):
        assert "<result>" not in prompts[i]
    for index, expected, absent in ((2, "co2", "计算完成"), (4, "42", "co2")):
        assert prompts[index].count("<result>") == 1
        body = prompts[index].split("<result>")[1].split("</result>")[0]
        assert expected in body and absent not in body
        assert "_forward" in body and "summary" in body
    assert len(final["results"]) == 2
    assert all((ext_workspace / row["snapshot_path"]).is_file() for row in final["results"])
    assert [b["status"] for b in final["host_blocks"] if b["kind"] == "result"] == ["consumed", "consumed"]

    from backend.workflow.results import Results

    results = Results(ext_workspace.parent)
    visible = {row["path"] for row in results.results()["records"]}
    for attempt in (1, 2, 3):
        directory = layout.RUN_META / "sessions" / f"ext-node.orchestrator.{attempt}"
        for name in ("injection.json", "injection.md"):
            rel = str(directory / name)
            assert (ext_workspace.parent / rel).is_file()
            if attempt == 1:
                assert rel in visible and results.read_result_file(rel)["text"]
            else:
                assert rel not in visible
                with pytest.raises(ValueError, match="中间结果"):
                    results.read_result_file(rel)

@pytest.mark.parametrize("mutation", [None, {"task": {"goal": ""}}, {"undeclared": None}])
def test_real_submit_archive_is_rechecked_by_graph(ext_workspace, ext_repo, monkeypatch, mutation):
    from backend.core.contracts.session_launch_spec import ModelProfile
    from backend.workflow.pi_driver import PiDriver
    from backend.workflow.submit_archive import archive_submit
    from harness.tools.mcp.submit import main as submit

    node = load_node(REPO, EXT_NODE)
    monkeypatch.setattr(layout, "_EXTRA_SPEC_SCAN_DIRS", [Path("src/tests/fixtures/spec_roots/ext")])
    monkeypatch.setenv("HARNESS_WORK_SERVER", "legacy_submit")
    monkeypatch.setenv("OPENLCA_DATABASE_NAME", "fixture")
    launcher = PiDriver(ext_repo, ModelProfile("p", "x", "m"), runtime=object())

    class Driver:
        def run_turn(self, req):
            launch, live = launcher.launch_spec(req)
            env = launch.mcp_bindings["submit"]["env"]
            for key, value in env.items():
                monkeypatch.setenv(key, value)
            monkeypatch.setattr(submit, "_BINDING_PATH", env["WORKFLOW_SPEC_BINDING_FILE"])
            payload = {"status": "assign_searcher", "task": {"goal": "查文献"}}
            assert not submit._accept({**payload, "task": {"goal": ""}})["accepted"]
            assert submit._accept(payload)["accepted"]
            archive = archive_submit(live.parent, req.attempt, {}, live=live)
            envelope = json.loads(archive.read_text())
            assert envelope["spec_id"] == "orchestrate" and envelope["protocol"] == 3
            if mutation:
                archive.write_text(json.dumps({**envelope, **mutation}))
            return TurnResult(submit=payload, submit_path=archive)

    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    ctx = NodeContext(ext_workspace, "archive", Driver(), Injector(ext_repo, ext_workspace), specs,
                      EventLog(ext_workspace), lambda _n: [])
    turn = NodeGraph(node, ctx)._agent_fn("orchestrator")({})
    if mutation is None:
        assert turn["next"] == "literature-searcher"
    elif "task" in mutation:
        assert "task.goal" in turn["feedback"]
        assert turn["next"] == "orchestrator"
    else:
        assert turn["outcome"]["kind"] == "failed"
        assert "undeclared" in turn["outcome"]["reason"]


@pytest.mark.parametrize("override", [
    {"target_agent": ""}, {"target_agent": "calculator"}, {"node_run_key": ""},
    {"node_run_key": "another-run"}, {"status": "consumed"}, {"status": "closed"},
])
def test_injector_skips_unaddressed_or_inactive_results(ext_workspace, override):
    node = load_node(REPO, EXT_NODE)
    hidden = ext_workspace / "snapshot.json"
    hidden.write_text("private fixture")
    block = {"status": "open", "kind": "result", "target_agent": "orchestrator",
             "node_run_key": node.run_key, "payload_ref": str(hidden), **override}
    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    prompt = Injector(REPO, ext_workspace)(node, "orchestrator", 2, None, specs, {"host_blocks": [block]})
    assert "private fixture" not in prompt and "<result>" not in prompt
