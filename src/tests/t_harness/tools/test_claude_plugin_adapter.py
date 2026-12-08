"""Claude Code plugin adapter → mcp_bindings / skills."""
from __future__ import annotations

pytest_plugins = ["tests.t_workflow.conftest"]

import json
from pathlib import Path

import pytest
import yaml

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import ConfigError, load_node
from backend.workflow.pi_driver import PiDriver, mcp_permission_tools
from backend.workflow.runner import TurnRequest
from harness.tools.claude_plugin import PluginAdapterError, load_plugin, resolve_plugins
from tests.t_workflow.conftest import make_node, node_ref, spec_ref, write_yaml

REPO = Path(__file__).resolve().parents[4]


MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


def test_load_bom_claims_check_plugin_expands_root_and_skills():
    plugin = load_plugin(REPO, "bom-claims-check")
    assert plugin.name == "bom-claims-check"
    assert len(plugin.mcp_servers) == 1
    server = plugin.mcp_servers[0]
    assert server.name == "bom_claims_check"
    assert "${" not in server.command
    assert all("${" not in a for a in server.args)
    assert str(plugin.root) in server.args[2] or server.args[-1].endswith("server.py")
    assert server.permissions.readonly_tools == ("check_claims",)
    assert any(p.endswith("skills/bom-claims-check/SKILL.md") for p in plugin.skill_paths)


def test_resolve_plugins_rejects_duplicate_server_names(tmp_path: Path):
    # Minimal second plugin that reuses bom_claims_check server id.
    other = tmp_path / "harness/tools/plugins/dup-claims"
    (other / ".claude-plugin").mkdir(parents=True)
    (other / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "dup-claims", "version": "0.0.1"}), encoding="utf-8"
    )
    (other / ".mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                "bom_claims_check": {
                    "command": "uv",
                    "args": ["run", "python", "${CLAUDE_PLUGIN_ROOT}/x.py"],
                }
            }
        }),
        encoding="utf-8",
    )
    (other / "x.py").write_text("print('x')\n", encoding="utf-8")
    (other / "harness.yaml").write_text(
        "servers:\n  bom_claims_check:\n    readonly_tools: [check_claims]\n",
        encoding="utf-8",
    )
    # Point adapter at tmp repo that also copies real plugin? Simpler: only load dup against itself twice.
    with pytest.raises(PluginAdapterError, match="duplicate MCP server"):
        resolve_plugins(tmp_path, ["dup-claims", "dup-claims"])


def test_http_mcp_rejected(tmp_path: Path):
    plug = tmp_path / "harness/tools/plugins/http-only"
    (plug / ".claude-plugin").mkdir(parents=True)
    (plug / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "http-only"}), encoding="utf-8"
    )
    (plug / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"remote": {"url": "https://example.com/mcp"}}}),
        encoding="utf-8",
    )
    with pytest.raises(PluginAdapterError, match="stdio-only"):
        load_plugin(tmp_path, "http-only")


def test_node_plugins_injects_binding(wf_root: Path):
    # Copy real plugin tree into temp project so launch_spec can resolve it.
    import shutil

    src = REPO / "harness/tools/plugins/bom-claims-check"
    dst = wf_root / "harness/tools/plugins/bom-claims-check"
    shutil.copytree(src, dst)
    # Existing MCP module import path still needed by server.py
    shutil.copytree(
        REPO / "harness/tools/mcp/bom_claims_check",
        wf_root / "harness/tools/mcp/bom_claims_check",
        dirs_exist_ok=True,
    )
    shutil.copytree(
        REPO / "harness/tools/shared/bom_claims_check",
        wf_root / "harness/tools/shared/bom_claims_check",
        dirs_exist_ok=True,
    )
    (wf_root / "harness/tools/claude_plugin").mkdir(parents=True, exist_ok=True)
    for name in ("__init__.py", "adapter.py"):
        (wf_root / "harness/tools/claude_plugin" / name).write_text(
            (REPO / "harness/tools/claude_plugin" / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    make_node(
        wf_root,
        "n-plugin",
        produces=[{"spec": spec_ref("paragraph"), "path": "out/p.md"}],
        agents={
            "executor": {
                "agent": "executor",
                "tools": {"plugins": ["bom-claims-check"]},
            },
            "reviewer": {"agent": "reviewer"},
        },
    )
    node = load_node(wf_root, node_ref("n-plugin"))
    assert node.agents["executor"].tools.plugins == ["bom-claims-check"]
    # Same as legacy tools.mcp without mcp_allow / deny_tools: grant server wildcard.
    assert mcp_permission_tools(wf_root, node, "executor") == ["mcp__bom_claims_check__*"]

    class FakeRuntime:
        def request(self, method, params=None, *, timeout=0):
            return {"status": "ok"}

    driver = PiDriver(wf_root, MODEL, runtime=FakeRuntime())
    req = TurnRequest(
        node=node,
        agent="executor",
        attempt=1,
        prompt="go",
        workspace=wf_root / "workspace",
        run_id="runplug01",
        session_key="n-plugin-executor",
        resume=False,
        extra={"system": "SYS"},
    )
    spec, _ = driver.launch_spec(req)
    assert "bom_claims_check" in spec.mcp_bindings
    binding = spec.mcp_bindings["bom_claims_check"]
    assert "${" not in binding["command"]
    assert all("${" not in str(a) for a in binding["args"])
    assert any(str(a).endswith("server.py") for a in binding["args"])
    assert "mcp__bom_claims_check__*" in spec.permission_policy.allowed_tools

    # Explicit mcp_allow keeps the concrete tool id (whitelist path).
    node.agents["executor"].tools.mcp_allow["bom_claims_check"] = ["check_claims"]
    assert mcp_permission_tools(wf_root, node, "executor") == [
        "mcp__bom_claims_check__check_claims"
    ]


def test_mcp_and_plugins_overlap_rejected(wf_root: Path):
    import shutil

    shutil.copytree(
        REPO / "harness/tools/plugins/bom-claims-check",
        wf_root / "harness/tools/plugins/bom-claims-check",
    )
    (wf_root / "harness/tools/mcp/bom_claims_check").mkdir(parents=True)
    write_yaml(
        wf_root / "harness/tools/mcp/bom_claims_check/v5.yaml",
        {
            "id": "bom_claims_check",
            "command": "uv",
            "args": ["run", "python", "harness/tools/mcp/bom_claims_check/main.py"],
            "readonly_tools": ["check_claims"],
            "write_tools": [],
            "deny_tools": [],
        },
    )
    (wf_root / "harness/tools/claude_plugin").mkdir(parents=True, exist_ok=True)
    for name in ("__init__.py", "adapter.py"):
        (wf_root / "harness/tools/claude_plugin" / name).write_text(
            (REPO / "harness/tools/claude_plugin" / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    make_node(
        wf_root,
        "n-overlap",
        produces=[{"spec": spec_ref("paragraph"), "path": "out/p.md"}],
        agents={
            "executor": {
                "agent": "executor",
                "tools": {
                    "mcp": ["bom_claims_check"],
                    "plugins": ["bom-claims-check"],
                },
            },
            "reviewer": {"agent": "reviewer"},
        },
    )
    with pytest.raises(ConfigError, match="both bind"):
        load_node(wf_root, node_ref("n-overlap"))
