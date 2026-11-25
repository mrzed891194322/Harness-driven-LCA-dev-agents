import asyncio
import json
from pathlib import Path
import shutil

import pytest
import yaml

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow import config, layout
from backend.workflow.config import Tools, load_node, load_spec
from backend.workflow.inject import Injector
from backend.workflow.pi_driver import PiDriver, preflight_mcp_requires
from backend.workflow.turn import TurnRequest
from harness.tools.mcp.config import load_v5_contract
from harness.tools.mcp.harness_work.main import create_server

ROOT = Path(__file__).resolve().parents[5]
EXT = "src/tests/fixtures/workflows/ext/nodes/ext-node.yaml"
TRIO = "src/tests/fixtures/workflows/trio/harness/workflows/nodes/fixture-trio.yaml"
EXT_SPECS = "src/tests/fixtures/spec_roots/ext"
PRODUCT = "harness/workflows/nodes/lca-mapping.yaml"
BENCH = sorted(str(p.relative_to(ROOT)) for p in (ROOT / ".benchmark").glob("*/harness/workflows/nodes/*.yaml"))
BASE = {"submit", "spec_inspect", "spec_validate"}


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    for rel in ["harness/specs", "harness/workflows", "harness/rules", EXT_SPECS, "src/tests/fixtures/workflows",
                *(f".benchmark/{name}/harness" for name in ("bom", "lci"))]:
        shutil.copytree(ROOT / rel, root / rel, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "harness/tools").symlink_to(ROOT / "harness/tools", target_is_directory=True)
    (root / "src/backend").symlink_to(ROOT / "src/backend", target_is_directory=True)
    monkeypatch.setattr(config, "ENV_FILE", ROOT / "src/tests/fixtures/snapshot_workspace/harness-test.env")
    monkeypatch.setattr(layout, "_EXTRA_SPEC_SCAN_DIRS", [Path(EXT_SPECS)])
    monkeypatch.setenv("HARNESS_WORK_SERVER", "harness_work")
    monkeypatch.setenv("OPENLCA_IPC_PORT", "1")
    return root


def launch(root, node, agent):
    req = TurnRequest(node, agent, 1, "offline", root / "workspace", "test", f"{node.id}.{agent}", False)
    return PiDriver(root, ModelProfile("offline", "test", "model"), runtime=object()).launch_spec(req)


@pytest.mark.parametrize("ref", [PRODUCT, TRIO, EXT, *BENCH])
def test_visible_matrix(project, ref, monkeypatch):
    node = load_node(project, ref)
    for agent in node.agents:
        spec, _ = launch(project, node, agent)
        env = spec.mcp_bindings["harness_work"]["env"]
        for k, v in env.items():
            assert "$" not in v and not v.startswith("!")
            monkeypatch.setenv(k, v)
        bound = node.spec_binding(project, agent)
        expected = BASE | ({"spec_scaffold"} if bound.form == "results" else set())
        visible = {s.split("__")[-1] for s in spec.permission_policy.allowed_tools if s.startswith("mcp__harness_work__")}
        assert visible == expected and "submit" not in spec.mcp_bindings
        assert spec.turn_context["settle"]["require_submit"]
        handler = create_server()._request_handlers["tools/list"].handler
        listed = asyncio.run(handler(None, None)).tools
        assert {t.name for t in listed} == expected
        assert {"package_hash", "rules_hash"}.isdisjoint(bound.model_dump())
        audit = []
        assert preflight_mcp_requires(project, ["mcp__harness_work__submit"], spec.mcp_bindings, audit) is None
        assert {r["env"] for r in audit if r["ok"]} == {"WORKFLOW_SPEC_BINDING_FILE", "WORKFLOW_WORK_CONTEXT"}


@pytest.mark.parametrize("key", ["readonly_tools", "write_tools", "deny_tools", "env", "binding"])
def test_contract_rejections(tmp_path, key):
    data = yaml.safe_load((ROOT / "harness/tools/mcp/harness_work/v5.yaml").read_text())
    folder = tmp_path / ("other" if key == "binding" else "harness_work")
    folder.mkdir()
    if key == "binding":
        data["id"] = "other"
    elif key == "env":
        data[key] = {data["host_env"][0]: "override"}
    else:
        data[key] = ["submit"]
    path = folder / "v5.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError):
        load_v5_contract(path)
    with pytest.raises(ValueError):
        Tools(mcp_allow={"harness_work": ["submit"]})


@pytest.mark.parametrize("ref", [PRODUCT, *BENCH])
def test_switch_and_narrowing(project, monkeypatch, ref):
    injector = Injector(project, project / "workspace")
    monkeypatch.setenv("HARNESS_WORK_SERVER", "legacy_submit")
    legacy = load_node(project, ref)
    prompts = {agent: injector.system(legacy, agent) for agent in legacy.agents}
    monkeypatch.delenv("HARNESS_WORK_SERVER")
    assert layout.work_server() == "harness_work"
    node = load_node(project, ref)
    for agent in node.agents:
        prompt = injector.system(node, agent)
        assert "mcp__harness_work__submit" in prompt and "mcp__submit__submit" not in prompt
        assert prompt.replace("mcp__harness_work__submit", "mcp__submit__submit") == prompts[agent]
        node.agents[agent].tools.mcp_allow["harness_work"] = ["spec_inspect"]
        spec, _ = launch(project, node, agent)
        names = {s.rsplit("__", 1)[-1] for s in spec.permission_policy.allowed_tools if s.startswith("mcp__harness_work__")}
        assert names == {"submit", "spec_inspect"}


def test_session_ready_and_required_files(project):
    from backend.workflow.events import EventLog
    from tests.t_workflow.test_pi_driver import FakeRuntime

    node = load_node(project, TRIO)
    ws = project / "workspace"
    req = TurnRequest(node, "reviewer", 1, "offline", ws, "test", "review", False)
    driver = PiDriver(project, ModelProfile("fixture", "test", "m"), runtime=FakeRuntime())
    driver.run_turn(req)
    ready, = [r for r in EventLog(ws).read() if r["kind"] == "session_ready"]
    assert ready["tools"] and ready["requires"] and ready["mcp_v5_sha256"]["harness_work"]
    assert ready["spec_id"] == "review-verdict" and ready["form"] == "receipt" and ready["binding_hash"]
    assert not {"package_hash", "rules_hash"}.intersection(ready)
    spec, _ = driver.launch_spec(req)
    env = spec.mcp_bindings["harness_work"]["env"]
    Path(env["WORKFLOW_WORK_CONTEXT"]).unlink()
    assert preflight_mcp_requires(project, spec.permission_policy.allowed_tools,
                                  spec.mcp_bindings) == "missing_host_file: WORKFLOW_WORK_CONTEXT"


def test_validate_node_outputs(project, monkeypatch):
    from harness.tools.mcp.harness_work.main import Work
    from harness.tools.mcp.harness_work.tools.validate import validate

    node = load_node(project, TRIO)
    spec, live = launch(project, node, "reviewer")
    for key, value in spec.mcp_bindings["harness_work"]["env"].items():
        monkeypatch.setenv(key, value)
    work = Work()
    assert validate(work, subject="node_produces")["node_gate"]["block_count"] > 0
    output = project / "workspace/artifacts/text/p.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("review target")
    assert validate(work, subject="node_produces")["ok"]
    assert not live.exists() and not live.with_name("submit_rejections.jsonl").exists()


def test_render_to_graph_and_record(project, monkeypatch):
    import hashlib
    from backend.workflow.events import EventLog
    from backend.workflow.node_graph import NodeContext, NodeGraph
    from backend.workflow.turn import TurnResult
    from backend.workflow.work_record import build_work_record
    from harness.tools.mcp.harness_work.main import Work, submit
    from harness.tools.mcp.harness_work.tools.render import render
    from harness.tools.mcp.harness_work.tools.scaffold import scaffold

    pkg = project / "harness/specs/render-fixture"
    shutil.copytree(project / "harness/specs/exec-handoff", pkg)
    schema = yaml.safe_load((pkg / "spec.yaml").read_text())
    script = b'def make(inputs):\n    return inputs["source"]["title"] + "\\n"\n'
    (pkg / "render.py").write_bytes(script)
    (pkg / "skeleton.json").write_text('{"title": "fixture"}')
    schema.update(id=pkg.name, delivery={"form": "workspace", "outputs": {
        "source": {"role": "authority", "skeleton": "skeleton.json"},
        "text": {"role": "derived", "render": "fixture"},
    }}, render={"fixture": {"entry": "render.py:make", "inputs": ["source"],
                            "sha256": hashlib.sha256(script).hexdigest()}})
    (pkg / "spec.yaml").write_text(yaml.safe_dump(schema))
    ref = "harness/workflows/nodes/render-fixture.yaml"
    (project / ref).write_text(yaml.safe_dump({"id": "render-fixture", "agents": {"executor": "executor"},
        "produces": [{"path": f"data/{path}", "output": slot, "spec": "harness/specs/render-fixture"}
                     for path, slot in [("source.json", "source"), ("rendered.md", "text")]]}))
    node = load_node(project, ref)
    driver = PiDriver(project, ModelProfile("p", "test", "m"), runtime=object())
    ws = project / "workspace"

    class Driver:
        def run_turn(self, req):
            spec, live = driver.launch_spec(req)
            for k, v in spec.mcp_bindings["harness_work"]["env"].items():
                monkeypatch.setenv(k, v)
            work = Work()
            assert set(work.visible) == BASE | {"spec_scaffold", "spec_render"}
            scaffold(work, "source")
            render(work, "text")
            assert submit({"status": "blocked", "reason": "fixture reason " * 3})["accepted"]
            return TurnResult(submit_path=live)

    specs = {p.spec: load_spec(project, p.spec) for p in node.produces}
    graph = NodeGraph(node, NodeContext(ws, "render", Driver(), lambda *_: "", specs, EventLog(ws),
                                        lambda _: [], repo_root=project))
    graph._agent_fn("executor")({})
    row, = [s for s in build_work_record(ws)["steps"] if s["kind"] == "render"]
    assert row["renderer"] == "fixture" and row["renderer_sha256"] == schema["render"]["fixture"]["sha256"]
    assert Path(row["path"]).read_text() == "fixture\n"
