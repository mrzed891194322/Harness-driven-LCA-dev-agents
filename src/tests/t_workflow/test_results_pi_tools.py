"""Offline: results-form agents get write tools + _results globs in launch_spec (N1)."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_node
from backend.workflow.pi_driver import PiDriver
from backend.workflow.runner import TurnRequest
from tests.t_workflow.conftest import REPO

EXT_NODE = "src/tests/fixtures/workflows/ext/nodes/ext-node.yaml"
MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


@pytest.fixture(autouse=True)
def _openlca_database_for_pi_driver(monkeypatch):
    monkeypatch.setenv("OPENLCA_DATABASE_NAME", "ecoinvent-fixture-db")


class _NoRuntime:
    def request(self, *_a, **_k):
        raise AssertionError("no runtime")


def test_results_agent_launch_spec_write_tools(tmp_path: Path):
    ws = tmp_path / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    node = load_node(REPO, EXT_NODE)
    req = TurnRequest(
        node=node,
        agent="literature-searcher",
        attempt=1,
        prompt="search",
        workspace=ws,
        run_id="lint-offline",
        session_key="ext-node.literature-searcher",
        resume=False,
        extra={"system": "SYS"},
    )
    driver = PiDriver(REPO, MODEL, runtime=_NoRuntime())
    spec, _ = driver.launch_spec(req)
    tools = spec.permission_policy.allowed_tools
    assert "write" in tools
    globs = spec.permission_policy.allowed_write_globs
    assert any("literature-searcher" in g and "_results" in g and "ext-node" in g for g in globs)
    denied = spec.permission_policy.denied_write_globs
    assert any("/results/" in g for g in denied)

def _check_pi_reads(spec, cases, searches=(), late_files=()):
    import json
    import subprocess

    program = """
        import fs from 'node:fs';
        import path from 'node:path';
        import assert from 'node:assert/strict';
        import { checkedLaunchSpec } from './src/pi-runtime/src/spec_validate.ts';
        import { PathGuard } from './src/pi-runtime/src/path_guard.ts';
        import { createGuardedReadTools } from './src/pi-runtime/src/guarded_read_tools.ts';
        const {spec, cases, searches, lateFiles} = JSON.parse(fs.readFileSync(0, 'utf8'));
        const guard = PathGuard.fromLaunchSpec(checkedLaunchSpec(spec));
        const tools = createGuardedReadTools(spec.resource_bindings.project_root, guard);
        for (const file of lateFiles) {
          fs.mkdirSync(path.dirname(file), {recursive: true});
          fs.writeFileSync(file, "fixture PRIVATE");
        }
        for (const [tool, path, allowed] of cases)
          assert.equal(!guard.onToolCall(tool, {path}), allowed, tool + ' ' + path);
        for (const [tool, input, expected, forbidden] of searches) {
          assert.equal(guard.onToolCall(tool, input), undefined);
          const result = await tools[tool].execute("call", input);
          const text = result.content[0].text;
          for (const token of expected) assert.ok(text.includes(token), JSON.stringify({tool, input, token, text}));
          for (const token of forbidden) assert.ok(!text.includes(token), JSON.stringify({tool, input, token, text}));
        }
    """
    subprocess.run(["node", "--import", "tsx", "--input-type=module", "-e", program],
                   input=json.dumps({"spec": spec.to_dict(), "cases": cases, "searches": searches,
                                     "lateFiles": list(map(str, late_files))}), text=True, cwd=REPO, check=True)


def _browse_cases(directory, visible, hidden):
    args = {"path": str(directory)} if directory is not None else {}
    return [(tool, {**args, **params}, visible, hidden)
            for tool, params in (("ls", {}), ("find", {"pattern": "*"}), ("grep", {"pattern": "fixture"}))]


@pytest.mark.parametrize("agent", ["orchestrator", "literature-searcher", "calculator", "reviewer"])
def test_launched_session_guards_private_results(tmp_path, agent):
    from backend.workflow.config import load_workflow

    ws = tmp_path / "workspace"
    node = load_node(REPO, EXT_NODE)
    _, ordinary = load_workflow(REPO, "bom-extract-04")
    node.agents["reviewer"] = ordinary[0].agents["reviewer"]
    node.rev = 1
    # Exercise the common writer grants as well as the agent-specific result grant.
    if agent == "calculator":
        node.agents[agent].access.write["produces"] = True
    req = TurnRequest(node, agent, 1, "fixture", ws, "offline", f"{node.id}.{agent}", False)
    driver = PiDriver(REPO, MODEL, runtime=_NoRuntime())
    spec, _ = driver.launch_spec(req)

    raw = ws / "artifacts/_results"
    snaps = ws / "runs" / node.run_key / "results"
    own = raw / node.run_key / agent / "data.json"
    peer = raw / node.run_key / ("literature-searcher" if agent == "calculator" else "calculator") / "data.json"
    public = ws / "artifacts/visible.md"
    snapshot = snaps / "1-producer.json"
    for f in (own, peer, public, snapshot):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("fixture")
    alias = ws / "artifacts/alias.json"
    alias.symlink_to(peer)
    cases = []
    for tool in ("read", "ls", "grep", "find"):
        for target in (
            peer, raw, raw / node.run_key, raw / node.id / agent / "data.json", alias, own.parent / ".." / peer.parent.name / peer.name,
            raw / "other-node" / agent / "data.json", ws / "runs/other-node/results/report.json",
            ws / "runs/_run/artifacts/_results" / node.id / agent,
        ):
            cases.append([tool, str(target), False])
        cases.extend([
            [tool, str(own), agent in ("calculator", "literature-searcher")],
            [tool, str(snapshot), agent == "orchestrator"],
            [tool, str(public), True],
            [tool, str(ws / "artifacts"), tool != "read"],
        ])
    policy = spec.permission_policy
    assert (str(snaps) + "/**" in policy.allowed_read_globs) == (agent == "orchestrator")
    assert (str(snaps) + "/**" in policy.denied_read_globs) == (agent != "orchestrator")
    node_dir = snaps.parent
    (node_dir / "notes.md").write_text("fixture public")
    hidden = ["_results", "alias.json", "PRIVATE"]
    searches = _browse_cases(ws / "artifacts", ["visible.md"], hidden)
    consumer = agent == "orchestrator"
    searches += _browse_cases(node_dir, ["notes.md"], [] if consumer else ["results", "1-producer.json"])
    if consumer:
        searches += [
            ("ls", {"path": str(node_dir)}, ["results/"], []),
            ("find", {"path": str(node_dir), "pattern": "*.json"}, ["results/1-producer.json"], []),
            ("grep", {"path": str(node_dir), "pattern": "fixture"}, ["results/1-producer.json"], []),
        ]
    _check_pi_reads(spec, cases, searches, [raw / node.run_key / "late-peer/late.json"])


@pytest.mark.parametrize("node_ref", [
    ".benchmark/bom/harness/workflows/nodes/bom-extract-04.yaml",
    "harness/workflows/nodes/write-paragraph.yaml",
    "src/tests/fixtures/workflows/trio/harness/workflows/nodes/fixture-trio.yaml",
])
def test_ordinary_node_can_browse_public_files_after_resume(tmp_path, node_ref):
    from backend.workflow import layout

    # Workspace precedes the repo lexically, exercising the host's actual sorted default roots.
    ws = tmp_path / "a-workspace"
    root = tmp_path / "repo"
    root.mkdir()
    for folder in ("harness", ".benchmark"):
        (root / folder).symlink_to(REPO / folder, target_is_directory=True)
    fixtures = root / "src/tests/fixtures"
    fixtures.parent.mkdir(parents=True)
    fixtures.symlink_to(REPO / "src/tests/fixtures", target_is_directory=True)
    node = load_node(REPO, node_ref)
    agent = node.flow.start
    req = TurnRequest(node, agent, 2, "fixture", ws, "offline", f"{node.id}.{agent}", True)
    launcher = PiDriver(root, MODEL, runtime=_NoRuntime())
    producer = "literature-searcher"
    previous = load_node(root, EXT_NODE)
    source, _ = launcher.launch_spec(TurnRequest(previous, producer, 1, "fixture", ws, req.run_id,
                                                 f"{previous.id}.{producer}", False))
    source_dir = layout.results_area_dir(ws, previous.id, producer, previous)
    assert str(source_dir) + "/**" in source.permission_policy.result_read_grants
    art = layout.artifacts_root_for_submit(ws, node)
    node_dir = layout.node_dir(ws, node.run_key)
    for file in (art / "visible.md", ws / "artifacts/plan/visible.md", node_dir / "work.md", source_dir / "raw.json",
                 ws / "runs/ext-node/results/previous.json", art / "_results/ext-node/peer/private.json"):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("fixture")
    spec, _ = launcher.launch_spec(req)
    hidden = ["_results", "results/", "private.json", "previous.json", "PRIVATE"]
    searches = (_browse_cases(None, ["visible.md"], hidden) +
                _browse_cases(art, ["visible.md"], hidden) + _browse_cases(node_dir, ["work.md"], hidden))
    cases = [[tool, str(private), False] for private in (source_dir, ws / "runs/ext-node/results/previous.json")
             for tool in ("read", "ls", "find", "grep")]
    cases.extend([["read", str(parent), False] for parent in (art, node_dir)])
    _check_pi_reads(spec, cases, searches, [node_dir / "results/late.json"])


@pytest.mark.parametrize("agent", ["literature-searcher", "orchestrator"])
def test_launched_result_grants_with_symlink_ancestor(tmp_path, monkeypatch, agent):
    from harness.tools.shared.control_openlca.path_scope import PathScopeError, check_path_args

    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    ws = alias / "workspace"
    node = load_node(REPO, EXT_NODE)
    node.agents[agent].tools.mcp = ["bom_claims_check"]
    req = TurnRequest(node, agent, 1, "fixture", ws, "offline", f"{node.id}.{agent}", False)
    spec, _ = PiDriver(REPO, MODEL, runtime=_NoRuntime()).launch_spec(req)
    for key, value in spec.mcp_bindings["bom_claims_check"]["env"].items():
        if key.startswith("WORKFLOW_"):
            monkeypatch.setenv(key, value)

    grant = (ws / "runs" / node.run_key / "results" if agent == "orchestrator"
             else ws / "artifacts/_results" / node.run_key / agent)
    grant.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (grant / "redirect").symlink_to(outside, target_is_directory=True)

    def check(cases):
        _check_pi_reads(spec, [["read", str(p), allowed] for p, allowed in cases])
        for path, allowed in cases:
            if allowed:
                check_path_args({"lci_dir": str(path)})
            else:
                with pytest.raises(PathScopeError):
                    check_path_args({"lci_dir": str(path)})

    check([(grant, True), (grant.resolve(), True), (grant / "redirect/file", False)])
    grant.rename(grant.with_name("original"))
    grant.symlink_to(outside, target_is_directory=True)
    check([(grant / "file", False), (outside / "file", False)])


def test_openlca_read_args_use_launched_private_scope(tmp_path, monkeypatch):
    import json

    from harness.tools.shared.control_openlca.path_scope import PathScopeError, check_path_args

    ws = tmp_path / "workspace"
    node = load_node(REPO, EXT_NODE)
    node.agents["calculator"].tools.mcp = ["bom_claims_check"]
    req = TurnRequest(node, "calculator", 1, "fixture", ws, "test", "ext-node.calculator", False)
    spec, _ = PiDriver(REPO, MODEL, runtime=_NoRuntime()).launch_spec(req)
    env = spec.mcp_bindings["bom_claims_check"]["env"]
    for key in ("WORKFLOW_READ_GLOBS", "WORKFLOW_WRITE_GLOBS", "WORKFLOW_DENIED_READ_GLOBS",
                "WORKFLOW_RESULT_READ_GRANTS"):
        monkeypatch.setenv(key, env[key])
    assert json.loads(env["WORKFLOW_DENIED_READ_GLOBS"]) == spec.permission_policy.denied_read_globs
    private = ws / "artifacts/_results/ext-node"
    check_path_args({"lci_dir": str(private / "calculator")})
    for denied in (private / "literature-searcher", private, ws / "artifacts", ws / "runs/ext-node/results"):
        with pytest.raises(PathScopeError):
            check_path_args({"lci_dir": str(denied)})
