"""harness-arch-v6 §4.5 / D22 O5 / O7: per-agent permissions compiled into the launch spec and PathGuard."""
from __future__ import annotations

import json

import pytest

from backend.workflow.access import compute_scope, system_tools
from backend.workflow.config import load_node
from backend.workflow.node_graph import write_control_context
from backend.workflow.pi_driver import PiDriver, mcp_permission_tools
from backend.workflow.turn import TurnRequest
from harness.tools.harness_control.pathguard import PathGuard
from tests.t_workflow.conftest import make_spec, make_workflow
from tests.t_workflow.test_pi_driver import MODEL, FakeRuntime

AGENTS = {"orchestrator": {"kind": "orchestrator"},
          "writer": {"kind": "worker", "writes": ["note_md"]},
          "helper": {"kind": "worker"},  # a worker without writes
          "reviewer": {"kind": "reviewer"}}


def _node(root, agents=AGENTS, **kw):
    make_workflow(root, "t-wf", {"a": {"agents": agents, **kw}})
    return load_node(root, "t-wf", "a")


def _launch(root, node, agent, grants=()):
    storage = root / "workspace/tmp/pi-workflow/r1" / f"t-wf__a.{agent}"
    ctx = write_control_context(root, node, agent, 1, storage, workspace=root / "workspace")
    req = TurnRequest(node=node, agent=agent, attempt=1, prompt="p", workspace=root / "workspace", run_id="r1",
                      session_key=f"t-wf/a.{agent}", resume=False,
                      extra={"control_context_path": str(ctx), "storage_dir": str(storage),
                             "message_grants": list(grants)})
    spec, _ = PiDriver(root, MODEL, runtime=FakeRuntime()).launch_spec(req)
    return spec


def _guard(spec):
    return PathGuard(spec.mcp_bindings["harness_control"]["env"])


def test_write_domain_is_own_slots_plus_own_notes_dir_for_writers_only(wf_root):
    node = _node(wf_root)
    ws, art = wf_root / "workspace", wf_root / "workspace/artifacts"
    w = compute_scope(wf_root, node, "writer")
    assert w.write_globs == sorted([f"{art}/a/note.md", f"{ws}/runs/t-wf/a/writer/**"])
    for agent in ("orchestrator", "helper", "reviewer"):
        assert compute_scope(wf_root, node, agent).write_globs == [], agent  # O5: no notes-dir write


def test_orchestrator_has_only_system_tools_and_read_only_files(wf_root):
    node = _node(wf_root)
    spec = _launch(wf_root, node, "orchestrator")
    tools = spec.permission_policy.allowed_tools
    assert sorted(t for t in tools if t.startswith("mcp__")) == [
        "mcp__harness_control__deliver", "mcp__harness_control__node_status", "mcp__harness_control__send"]
    assert not {"write", "edit"} & set(tools) and {"read", "ls"} <= set(tools)
    assert spec.permission_policy.allowed_write_globs == []
    assert set(spec.mcp_bindings) == {"harness_control"}
    assert mcp_permission_tools(wf_root, node, "orchestrator") == []


@pytest.mark.parametrize("agent,expect", [("writer", {"send", "spec_inspect", "spec_validate"}),
                                          ("helper", {"send"}), ("reviewer", {"send"})])
def test_sub_agents_see_send_only_plus_writer_helpers(wf_root, agent, expect):
    node = _node(wf_root)
    assert set(system_tools(wf_root, node, agent)) == expect
    tools = _launch(wf_root, node, agent).permission_policy.allowed_tools
    assert {t.removeprefix("mcp__harness_control__") for t in tools if t.startswith("mcp__harness_control__")} == expect
    assert "mcp__harness_control__deliver" not in tools and "mcp__harness_control__node_status" not in tools


def test_scaffold_and_render_only_with_matching_slots(wf_root):
    pkg = make_spec(wf_root, "t-rich", outputs={
        "doc_json": {"role": "authority", "schema": "template/s.json", "skeleton": "template/k.json"},
        "doc_md": {"role": "derived", "derived_from": "doc_json", "render": "md"}})
    (pkg / "template").mkdir()
    (pkg / "template/s.json").write_text('{"type": "object"}', encoding="utf-8")
    (pkg / "template/k.json").write_text("{}", encoding="utf-8")
    import hashlib
    (pkg / "render").mkdir()
    (pkg / "render/r.py").write_text("def render(inputs):\n    return 'x'\n", encoding="utf-8")
    data = json.loads(json.dumps(__import__("yaml").safe_load((pkg / "spec.yaml").read_text())))
    data["render"] = {"md": {"entry": "render/r.py:render", "version": "1.0.0", "inputs": ["doc_json"],
                             "sha256": hashlib.sha256((pkg / "render/r.py").read_bytes()).hexdigest()}}
    (pkg / "spec.yaml").write_text(__import__("yaml").safe_dump(data), encoding="utf-8")
    agents = {"orchestrator": {"kind": "orchestrator"}, "writer": {"kind": "worker", "writes": ["doc_json", "doc_md"]},
              "reviewer": {"kind": "reviewer"}}
    node = _node(wf_root, agents, spec="t-rich", slots={"doc_json": "d/d.json", "doc_md": "d/d.md"})
    assert set(system_tools(wf_root, node, "writer")) == {"send", "spec_inspect", "spec_validate",
                                                          "spec_scaffold", "spec_render"}


def test_o5_other_agents_dirs_and_messages_denied_until_granted(wf_root):
    node = _node(wf_root)
    ws = wf_root / "workspace"
    for d in ("writer", "reviewer", "messages", "messages/files/abcd1234"):
        (ws / "runs/t-wf/a" / d).mkdir(parents=True, exist_ok=True)
        (ws / "runs/t-wf/a" / d / "x.md").write_text("x", encoding="utf-8")
    spec = _launch(wf_root, node, "reviewer")
    g = _guard(spec)
    rel = lambda p: (ws / p).relative_to(wf_root)  # noqa: E731
    assert g.can_read(rel("runs/t-wf/a/reviewer/x.md"))  # own dir
    assert not g.can_read(rel("runs/t-wf/a/writer/x.md"))
    assert not g.can_read(rel("runs/t-wf/a/messages/x.md"))
    assert not g.can_read(rel("runs/t-wf/a/messages/files/abcd1234/x.md"))
    pol = spec.permission_policy
    assert not any(g_.endswith("runs/t-wf/a/**") for g_ in pol.allowed_read_globs + pol.allowed_write_globs)
    granted = _guard(_launch(wf_root, node, "reviewer", grants=["runs/t-wf/a/writer/x.md"]))
    assert granted.can_read(rel("runs/t-wf/a/writer/x.md"))
    assert not granted.can_read(rel("runs/t-wf/a/messages/x.md"))


def test_o7_file_slot_grant_covers_neither_parent_nor_sibling(wf_root):
    pkg = make_spec(wf_root, "t-two", outputs={"a_md": {"role": "authority"}, "b_md": {"role": "authority"}})
    assert pkg.is_dir()
    agents = {"orchestrator": {"kind": "orchestrator"}, "wa": {"kind": "worker", "writes": ["a_md"]},
              "wb": {"kind": "worker", "writes": ["b_md"]}, "reviewer": {"kind": "reviewer"}}
    node = _node(wf_root, agents, spec="t-two", slots={"a_md": "d/a.md", "b_md": "d/b.md"})
    g = _guard(_launch(wf_root, node, "wa"))
    assert g.write_target("workspace/artifacts/d/a.md")
    for other in ("workspace/artifacts/d/b.md", "workspace/artifacts/d/c.md", "workspace/artifacts/d"):
        with pytest.raises(PermissionError):
            g.write_target(other)


def test_o7_dir_slot_grants_the_dir_and_its_contents_only(wf_root):
    make_spec(wf_root, "t-dir", outputs={"lci_dir": {"role": "dir"}, "note_md": {"role": "authority"}})
    agents = {"orchestrator": {"kind": "orchestrator"}, "w": {"kind": "worker", "writes": ["lci_dir"]},
              "n": {"kind": "worker", "writes": ["note_md"]}, "reviewer": {"kind": "reviewer"}}
    node = _node(wf_root, agents, spec="t-dir", slots={"lci_dir": "m/LCI", "note_md": "m/n.md"})
    art = wf_root / "workspace/artifacts"
    assert compute_scope(wf_root, node, "w").write_globs[0] == f"{art}/m/LCI/**"
    g = _guard(_launch(wf_root, node, "w"))
    assert g.write_target("workspace/artifacts/m/LCI/processes/p.json")
    for other in ("workspace/artifacts/m/n.md", "workspace/artifacts/m/LCI2/x.json", "workspace/artifacts/m/x"):
        with pytest.raises(PermissionError):
            g.write_target(other)


def test_launch_spec_has_no_whole_node_runs_grant(lca_root):
    from backend.workflow.config import load_workflow

    _, nodes = load_workflow(lca_root, "full-lca")
    for node in nodes:
        for agent in node.all_agents:
            s = compute_scope(lca_root, node, agent)
            assert not any(g.endswith(f"runs/{node.run_path}/**") for g in s.read_globs + s.write_globs)
            assert s.denied_read_globs == [f"{lca_root}/workspace/runs/{node.run_path}/*/**"]
