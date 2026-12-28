"""Tool plugin adapter → mcp_bindings / skills (harness/tools/<id>/)."""
from __future__ import annotations

pytest_plugins = ["tests.t_workflow.conftest"]

import json
from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import ConfigError, load_node
from backend.workflow.node_graph import write_control_context
from backend.workflow.pi_driver import PiDriver, mcp_permission_tools
from backend.workflow.runner import TurnRequest
from harness.tools._adapter import PluginAdapterError, is_plugin_dir, list_plugins, load_plugin, resolve_plugins
from tests.t_workflow.conftest import make_workflow

REPO = Path(__file__).resolve().parents[4]
MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


def test_list_plugins_skips_reserved_dirs():
    names = list_plugins(REPO)
    assert "bom_claims_check" in names
    assert "harness_control" in names
    assert "shared" not in names
    assert "skills" not in names
    assert "_adapter" not in names
    assert not is_plugin_dir(REPO / "harness/tools/shared")


def test_local_benchmark_packages_are_not_discovered(tmp_path: Path):
    from backend.workflow.layout import spec_scan_dirs, workflow_scan_dirs

    local = Path(".benchmark/lci/harness")
    plugin = tmp_path / local / "tools-v6" / "local_only"
    plugin.mkdir(parents=True)
    (plugin / ".mcp.json").write_text("{}", encoding="utf-8")
    assert is_plugin_dir(plugin)
    assert "local_only" not in list_plugins(tmp_path)
    with pytest.raises(PluginAdapterError, match="plugin not found"):
        load_plugin(tmp_path, "local_only")
    assert local / "workflows-v6" not in workflow_scan_dirs()
    assert local / "specs-v6" not in spec_scan_dirs()


def test_load_bom_claims_check_plugin_expands_root_and_skills():
    plugin = load_plugin(REPO, "bom_claims_check")
    assert plugin.name == "bom-claims-check"
    assert len(plugin.mcp_servers) == 1
    server = plugin.mcp_servers[0]
    assert server.name == "bom_claims_check"
    assert all("${" not in a for a in server.args)
    assert server.args[-1].endswith("main.py") or any(str(a).endswith("main.py") for a in server.args)
    assert server.permissions.readonly_tools == ("check_claims",)
    assert any(p.endswith("skills/bom-claims-check/SKILL.md") for p in plugin.skill_paths)


def test_host_bound_harness_control_not_in_tools_plugins():
    with pytest.raises(PluginAdapterError, match="host-bound"):
        resolve_plugins(REPO, ["harness_control"])
    plugin = load_plugin(REPO, "harness_control", allow_host_binding=True)
    assert plugin.mcp_servers[0].permissions.binding == "host"


def test_http_mcp_rejected(tmp_path: Path):
    plug = tmp_path / "harness/tools/http_only"
    (plug / ".claude-plugin").mkdir(parents=True)
    (plug / ".claude-plugin/plugin.json").write_text(json.dumps({"name": "http-only"}), encoding="utf-8")
    (plug / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"remote": {"url": "https://example.com/mcp"}}}),
        encoding="utf-8",
    )
    with pytest.raises(PluginAdapterError, match="stdio-only"):
        load_plugin(tmp_path, "http_only")


def _plugin_root(wf_root):
    import shutil

    for name in ("bom_claims_check",):
        src, dst = REPO / "harness/tools" / name, wf_root / "harness/tools" / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(REPO / "harness/tools/shared/bom_claims_check", wf_root / "harness/tools/shared/bom_claims_check",
                    dirs_exist_ok=True)


def _agents(**writer):
    return {"orchestrator": {"kind": "orchestrator"},
            "writer": {"kind": "worker", "writes": ["note_md"], **writer},
            "reviewer": {"kind": "reviewer", "tools": ["bom_claims_check"]}}


def test_agent_tools_inject_binding(wf_root: Path):
    _plugin_root(wf_root)
    make_workflow(wf_root, "t-wf", {"n": {"agents": _agents(tools=["bom_claims_check"])}})
    node = load_node(wf_root, "t-wf", "n")
    assert node.agent("writer").tools == ["bom_claims_check"]
    assert mcp_permission_tools(wf_root, node, "writer") == ["mcp__bom_claims_check__check_claims"]  # v6: explicit ids, no wildcard
    assert mcp_permission_tools(wf_root, node, "orchestrator") == []

    class FakeRuntime:
        def request(self, method, params=None, *, timeout=0):
            return {"status": "ok"}

    storage = wf_root / "workspace/tmp/pi-workflow/runplug01/t-wf__n.writer"
    ctx = write_control_context(wf_root, node, "writer", 1, storage, workspace=wf_root / "workspace")
    req = TurnRequest(node=node, agent="writer", attempt=1, prompt="go", workspace=wf_root / "workspace",
                      run_id="runplug01", session_key="t-wf/n.writer", resume=False,
                      extra={"system": "SYS", "control_context_path": str(ctx), "storage_dir": str(storage)})
    spec, _ = PiDriver(wf_root, MODEL, runtime=FakeRuntime()).launch_spec(req)
    assert {"bom_claims_check", "harness_control"} <= set(spec.mcp_bindings)
    binding = spec.mcp_bindings["bom_claims_check"]
    assert all("${" not in str(a) for a in binding["args"])
    assert any(str(a).endswith("main.py") for a in binding["args"])
    assert "mcp__bom_claims_check__check_claims" in spec.permission_policy.allowed_tools


def test_allow_narrows_one_server(wf_root: Path):
    _plugin_root(wf_root)
    make_workflow(wf_root, "t-wf", {"n": {"agents": _agents(tools=["bom_claims_check"],
                                                            allow={"bom_claims_check": ["check_claims"]})}})
    node = load_node(wf_root, "t-wf", "n")
    assert mcp_permission_tools(wf_root, node, "writer") == ["mcp__bom_claims_check__check_claims"]


def test_unknown_tool_package_rejected(wf_root: Path):
    make_workflow(wf_root, "t-wf", {"n": {"agents": _agents(tools=["no_such_pkg"])}})
    with pytest.raises((ConfigError, PluginAdapterError)):
        node = load_node(wf_root, "t-wf", "n")
        mcp_permission_tools(wf_root, node, "writer")
