"""t_workflow fixtures for harness-arch-v6: throwaway project roots with workflow packages + product spec packages."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
SPEC = "t-note"  # default product spec of the synthetic workflows (one markdown slot)


def write_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def install_stub_plugin(root: Path, plugin_id: str, *, server: str | None = None,
                        readonly=None, write=None, deny=None, timeout: int = 10) -> None:
    """Minimal user tool package under harness/tools/<id>/ (one MCP server)."""
    server = server or plugin_id
    plug = root / "harness/tools" / plugin_id
    (plug / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (plug / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": plugin_id.replace("_", "-"), "version": "0.0.1"}), encoding="utf-8")
    (plug / ".mcp.json").write_text(json.dumps({"mcpServers": {server: {
        "command": "uv", "args": ["run", "python", "${CLAUDE_PLUGIN_ROOT}/main.py"]}}}), encoding="utf-8")
    (plug / "main.py").write_text("print('stub')\n", encoding="utf-8")
    write_yaml(plug / "harness.yaml", {"servers": {server: {
        "readonly_tools": list(readonly or []), "write_tools": list(write or []),
        "deny_tools": list(deny or []), "tool_timeout_sec": timeout}}})


NOTE_CHECK = '''from spec_runtime.api import Finding


def check(ctx):
    """Blocks when any file slot contains BAD (lets tests drive the product gate)."""
    out = []
    for slot, reader in ctx.outputs.items():
        if reader.root.is_file() and "BAD" in reader.read_text():
            out.append(Finding("note_bad", "block", f"{slot} 含 BAD"))
    return out
'''


def make_spec(root: Path, spec_id: str = SPEC, *, outputs=None, inputs=None, checks=None,
              prompt: str = "写一份交付物。") -> Path:
    """Product spec package harness/specs/<id>/ (v2 manifest)."""
    pkg = root / "harness/specs" / spec_id
    data = {"id": spec_id, "kind": "product", "version": "1.0.0", "format": "spec-package/v2",
            "title": spec_id, "prompt": "prompt.md",
            "outputs": outputs or {"note_md": {"role": "authority"}}}
    if inputs:
        data["inputs"] = inputs
    data["checks"] = checks or [{"entry": "checks/note.py:check", "severity": "block"}]
    write_yaml(pkg / "spec.yaml", data)
    (pkg / "checks").mkdir(parents=True, exist_ok=True)
    (pkg / "checks/note.py").write_text(NOTE_CHECK, encoding="utf-8")
    (pkg / "prompt.md").write_text(prompt + "\n", encoding="utf-8")
    return pkg


def default_agents(writes=("note_md",)) -> dict:
    return {"orchestrator": {"kind": "orchestrator"},
            "writer": {"kind": "worker", "writes": list(writes)},
            "reviewer": {"kind": "reviewer"}}


def make_node(pkg: Path, node_id: str, *, spec: str = SPEC, slots=None, agents=None, orchestrator="orchestrator",
              **fields) -> Path:
    """nodes/<node>/node.yaml + agents/<id>.yaml inside a workflow package."""
    agents = agents or default_agents()
    node_dir = pkg / "nodes" / node_id
    subs = [a for a in agents if a != orchestrator]
    data = {"id": node_id, "produces": {"spec": spec, "slots": slots or {"note_md": f"{node_id}/note.md"}},
            **fields, "orchestrator": orchestrator, "agents": subs}
    write_yaml(node_dir / "node.yaml", data)
    for agent_id, cfg in agents.items():
        write_yaml(node_dir / "agents" / f"{agent_id}.yaml", {"id": agent_id, **cfg})
    return node_dir


def make_workflow(root: Path, wid: str = "t-wf", nodes=None, **fields) -> Path:
    """harness/workflows/<wid>/ with ``nodes`` = list of node ids or {id: make_node kwargs}."""
    pkg = root / "harness/workflows" / wid
    nodes = nodes or ["draft"]
    specs = nodes if isinstance(nodes, dict) else {n: {} for n in nodes}
    write_yaml(pkg / "workflow.yaml", {"id": wid, "format": "workflow-package/v1", **fields, "nodes": list(specs)})
    for node_id, kw in specs.items():
        make_node(pkg, node_id, **kw)
    return pkg


@pytest.fixture
def wf_root(tmp_path: Path) -> Path:
    """A throwaway project root: real rules + message spec + harness_control, a synthetic product spec."""
    root = tmp_path / "proj"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(REPO / "harness/rules", root / "harness/rules", ignore=ignore)
    shutil.copytree(REPO / "harness/specs/message", root / "harness/specs/message", ignore=ignore)
    shutil.copytree(REPO / "harness/tools/harness_control", root / "harness/tools/harness_control", ignore=ignore)
    (root / "harness/knowledge").mkdir(parents=True)
    make_spec(root)
    (root / "workspace/artifacts").mkdir(parents=True)
    (root / "workspace/input").mkdir(parents=True)
    (root / ".local/plan").mkdir(parents=True)
    (root / ".local/input-staging/knowledge").mkdir(parents=True)
    (root / ".local/input-staging/bom").mkdir(parents=True)
    (root / ".local/input-staging/lci").mkdir(parents=True)
    (root / ".local/input-staging/previous").mkdir(parents=True)
    (root / "workspace/.gitignore").write_text("!\n", encoding="utf-8")
    (root / "workspace/runs").mkdir(parents=True)
    (root / "workspace/runs/README.md").write_text("runs\n", encoding="utf-8")
    (root / "workspace/tmp").mkdir(parents=True)
    (root / "workspace/tmp/README.md").write_text("tmp\n", encoding="utf-8")
    return root


@pytest.fixture
def lca_root(tmp_path: Path) -> Path:
    """A throwaway project root with the standard full-lca package and LCA specs."""
    root = tmp_path / "lca"
    ignore = shutil.ignore_patterns("__pycache__")
    for rel in ("harness/rules", "harness/specs", "harness/workflows", "harness/knowledge"):
        if (REPO / rel).exists():
            shutil.copytree(REPO / rel, root / rel, ignore=ignore, symlinks=True)
    (root / "harness/tools").symlink_to(REPO / "harness/tools", target_is_directory=True)
    (root / "workspace/artifacts").mkdir(parents=True)
    (root / "workspace/input").mkdir(parents=True)
    (root / ".local/plan").mkdir(parents=True)
    (root / ".local/input-staging/knowledge").mkdir(parents=True)
    (root / ".local/input-staging/bom").mkdir(parents=True)
    (root / ".local/input-staging/lci").mkdir(parents=True)
    (root / ".local/input-staging/previous").mkdir(parents=True)
    # tracked placeholders
    (root / "workspace/.gitignore").write_text("!\n", encoding="utf-8")
    (root / "workspace/runs").mkdir(parents=True)
    (root / "workspace/runs/README.md").write_text("runs\n", encoding="utf-8")
    (root / "workspace/tmp").mkdir(parents=True)
    (root / "workspace/tmp/README.md").write_text("tmp\n", encoding="utf-8")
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


@pytest.fixture
def revision_root(lca_root):
    """Build a revision-only test package without shipping a second workflow."""
    base = lca_root / "harness/workflows"
    folder = base / "revise-lca"
    shutil.copytree(base / "full-lca", folder)
    path = folder / "workflow.yaml"
    wf = yaml.safe_load(path.read_text())
    wf.update(id="revise-lca", plan_file="revise_plan.yaml", max_redos=1)
    write_yaml(path, wf)
    node = folder / "nodes/lca-bom/node.yaml"
    data = yaml.safe_load(node.read_text())
    data["requires"] = ["plan/revise_plan.yaml", "previous/bom/bom.json"]
    write_yaml(node, data)
    mapping = folder / "nodes/lca-mapping/node.yaml"
    data = yaml.safe_load(mapping.read_text())
    data["requires"].append("previous/mapping/mapping.json")
    write_yaml(mapping, data)
    return lca_root
