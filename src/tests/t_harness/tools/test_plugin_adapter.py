"""Tool plugin adapter → mcp_bindings / skills (harness/tools/<id>/)."""
from __future__ import annotations

pytest_plugins = ["tests.t_workflow.conftest"]

import json
from pathlib import Path

import pytest

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import ConfigError, load_node
from backend.workflow.pi_driver import PiDriver, mcp_permission_tools
from backend.workflow.runner import TurnRequest
from harness.tools._adapter import PluginAdapterError, is_plugin_dir, list_plugins, load_plugin, resolve_plugins
from tests.t_workflow.conftest import make_node, node_ref, spec_ref, write_yaml

REPO = Path(__file__).resolve().parents[4]
MODEL = ModelProfile(profile_id="p", provider="x", model_id="m", display_name="m")


def test_list_plugins_skips_reserved_dirs():
    names = list_plugins(REPO)
    assert "bom_claims_check" in names
    assert "lca_harness" in names
    assert "shared" not in names
    assert "skills" not in names
    assert "_adapter" not in names
    assert not is_plugin_dir(REPO / "harness/tools/shared")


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


def test_host_bound_lca_harness_not_in_tools_plugins():
    with pytest.raises(PluginAdapterError, match="host-bound"):
        resolve_plugins(REPO, ["lca_harness"])
    plugin = load_plugin(REPO, "lca_harness", allow_host_binding=True)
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


def test_node_plugins_injects_binding(wf_root: Path):
    import shutil

    for name in ("bom_claims_check", "_adapter"):
        src = REPO / "harness/tools" / name
        dst = wf_root / "harness/tools" / name
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(
        REPO / "harness/tools/shared/bom_claims_check",
        wf_root / "harness/tools/shared/bom_claims_check",
        dirs_exist_ok=True,
    )

    make_node(
        wf_root,
        "n-plugin",
        produces=[{"spec": spec_ref("paragraph"), "path": "out/p.md"}],
        agents={
            "executor": {"agent": "executor", "tools": {"plugins": ["bom_claims_check"]}},
            "reviewer": {"agent": "reviewer"},
        },
    )
    node = load_node(wf_root, node_ref("n-plugin"))
    assert node.agents["executor"].tools.plugins == ["bom_claims_check"]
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
    assert all("${" not in str(a) for a in binding["args"])
    assert any(str(a).endswith("main.py") for a in binding["args"])
    assert "mcp__bom_claims_check__*" in spec.permission_policy.allowed_tools

    node.agents["executor"].tools.mcp_allow["bom_claims_check"] = ["check_claims"]
    assert mcp_permission_tools(wf_root, node, "executor") == [
        "mcp__bom_claims_check__check_claims"
    ]


def test_tools_mcp_field_rejected(wf_root: Path):
    make_node(
        wf_root,
        "n-old-mcp",
        produces=[{"spec": spec_ref("paragraph"), "path": "out/p.md"}],
        agents={
            "executor": {"agent": "executor", "tools": {"mcp": ["bom_claims_check"]}},
            "reviewer": {"agent": "reviewer"},
        },
    )
    with pytest.raises(ConfigError, match="mcp"):
        load_node(wf_root, node_ref("n-old-mcp"))
