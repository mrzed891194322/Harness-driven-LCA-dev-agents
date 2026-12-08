from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]


def node_ref(node_id: str) -> str:
    """Repo-root-relative path to a product node YAML (tests / orch ``nodes:``)."""
    return f"harness/workflows/nodes/{node_id}.yaml"


def spec_ref(spec_id: str) -> str:
    """Repo-root-relative path to a product spec YAML (``produces.spec``)."""
    return f"harness/specs/{spec_id}.yaml"


def _as_spec_ref(spec: str) -> str:
    if not spec or "/" in spec or spec.startswith("."):
        return spec
    return spec_ref(spec)


def install_stub_plugin(root: Path, plugin_id: str, *, server: str | None = None,
                        readonly=None, write=None, deny=None, timeout: int = 10) -> None:
    """Minimal tool plugin under harness/tools/<id>/ for workflow unit tests."""
    import json

    server = server or plugin_id
    plug = root / "harness/tools" / plugin_id
    (plug / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (plug / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": plugin_id.replace("_", "-"), "version": "0.0.1"}),
        encoding="utf-8",
    )
    (plug / ".mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                server: {
                    "command": "uv",
                    "args": ["run", "python", "${CLAUDE_PLUGIN_ROOT}/main.py"],
                }
            }
        }),
        encoding="utf-8",
    )
    (plug / "main.py").write_text("print('stub')\n", encoding="utf-8")
    write_yaml(
        plug / "harness.yaml",
        {
            "servers": {
                server: {
                    "readonly_tools": list(readonly or []),
                    "write_tools": list(write or []),
                    "deny_tools": list(deny or []),
                    "tool_timeout_sec": timeout,
                }
            }
        },
    )


def write_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def make_node(root: Path, node_id: str, *, requires=(), produces=(), flow=None, agents=None) -> None:
    """Node YAML; ``flow`` omitted = config.default_flow (executor -> reviewer, reject max 3)."""
    prods = []
    for p in produces:
        item = dict(p)
        if item.get("spec"):
            item["spec"] = _as_spec_ref(item["spec"])
        prods.append(item)
    data = {"id": node_id, "requires": list(requires), "produces": prods,
            "agents": agents or {"executor": "executor", "reviewer": "reviewer"}}
    if flow is not None:
        data["flow"] = flow
    write_yaml(root / "harness/workflows/nodes" / f"{node_id}.yaml", data)


@pytest.fixture
def wf_root(tmp_path: Path) -> Path:
    """A throwaway project root with the real workflow rules and simple specs."""
    root = tmp_path / "proj"
    shutil.copytree(REPO / "harness/tools/lca_harness", root / "harness/tools/lca_harness")
    shutil.copytree(REPO / "harness/rules", root / "harness/rules")
    shutil.copytree(REPO / "harness/workflows/agents", root / "harness/workflows/agents")
    (root / "harness/knowledge").mkdir(parents=True)
    (root / "harness/tools/skills").mkdir(parents=True)
    (root / "harness/specs").mkdir(parents=True)
    for pkg in ("orchestrate", "review-verdict", "exec-handoff"):
        shutil.copytree(REPO / "harness/specs" / pkg, root / "harness/specs" / pkg)
    for spec in ("paragraph", "summary"):
        write_yaml(root / "harness/specs" / f"{spec}.yaml", {"description": f"写一份 {spec}。\n", "schema": None, "checks": []})
    (root / "workspace").mkdir()
    return root


@pytest.fixture(autouse=True)
def _isolated_env_file(tmp_path, monkeypatch):
    """Template vars / retry schedule come from a temp .env, never the repo's real one (Q4)."""
    from backend.workflow import config

    env = tmp_path / "test.env"
    env.write_text('HARNESS_LANGUAGE="中文"\nOPENLCA_PROJECT_CATEGORY="202606-harness-agent-LCA"\n', encoding="utf-8")
    monkeypatch.setattr(config, "ENV_FILE", env)
    for key in ("HARNESS_LANGUAGE", "OPENLCA_PROJECT_CATEGORY", "PI_MODEL_RETRY_DELAYS_S"):
        monkeypatch.delenv(key, raising=False)
    return env
