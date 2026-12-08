"""Fixed v5 layout constants.

Product harness lives under ``harness/``. Eval variants live under
``.benchmark/bom/harness/`` and ``.benchmark/lci/harness/`` (same sub-layout). Orchestration **API ids** are still
file stems discovered by scanning both orch folders; YAML ``nodes:`` /
``produces.spec`` refs are always **repo-root-relative paths** (no short-name
lookup, no extras-first fallback). Rules stay product-side. Agents default to product ``harness/workflows/agents/``; nodes may also path-ref ``.benchmark/.../agents/*.yaml``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .historical_submit_audit import LEGACY_WORK_SERVER_ENV

HARNESS_DIRS = ("rules", "specs", "knowledge", "tools", "workflows")
RULES_GLOBAL = Path("harness/rules/global")
SPECS = Path("harness/specs")
KNOWLEDGE = Path("harness/knowledge")
TOOLS = Path("harness/tools")
TOOLS_SKILLS = Path("harness/tools/skills")
WORKFLOWS = Path("harness/workflows")
NODES = WORKFLOWS / "nodes"
ORCHESTRATIONS = WORKFLOWS / "orchestrations"
AGENTS = WORKFLOWS / "agents"

# Folders scanned for API orch ids (list_workflows / start by stem) and for
# GUI listing / FS read grants. Not used to resolve short node/spec names.
ORCH_SCAN_DIRS: tuple[Path, ...] = (
    Path("harness/workflows/orchestrations"),
    Path(".benchmark/bom/harness/workflows/orchestrations"),
    Path(".benchmark/lci/harness/workflows/orchestrations"),
)
NODE_SCAN_DIRS: tuple[Path, ...] = (
    Path("harness/workflows/nodes"),
    Path(".benchmark/bom/harness/workflows/nodes"),
    Path(".benchmark/lci/harness/workflows/nodes"),
)
SPEC_SCAN_DIRS: tuple[Path, ...] = (
    Path("harness/specs"),
    Path(".benchmark/bom/harness/specs"),
    Path(".benchmark/lci/harness/specs"),
)

WORKSPACE = Path("workspace")
ARTIFACTS = WORKSPACE / "artifacts"
PLAN_DIR = ARTIFACTS / "plan"
RUNS = WORKSPACE / "runs"
RUN_META = RUNS / "_run"
# Per workflow-run deliverables (under workspace root, cleared with runs/_run on prepare_fresh).
RUN_DELIVERABLES_REL = Path("runs") / "_run" / "artifacts"
# Agent-owned intermediates (notes, drafts); cleared with ``runs/_run`` on prepare_fresh.
RUN_NOTES_REL = Path("runs") / "_run" / "notes"
RUN_FEEDBACK_REL = Path("runs") / "_run" / "feedback"
# Legacy batch snapshots (pre _run deliverables): ``artifacts/bom/claims.json`` under run dir.
LEGACY_CLAIMS_REL = Path("artifacts") / "bom" / "claims.json"

# Injected on bom-extract tiers instead of the LCA ``write_boundary`` bullet in 00-redlines.yaml.
BOM_EXTRACT_WRITE_BOUNDARY_ITEM = (
    "只能写入宿主授予的目录：本节点的 `workspace/runs/_run/notes/<节点>/`（中间笔记与草稿）"
    "和本节点交付物对应的 `workspace/runs/_run/artifacts/<类型>/`。越界读写会被宿主拦截并记录。"
)

# Pi / MCP tool id exposed to the model for harness submit.
WORK_SERVER = "lca_harness"
WORK_SERVER_ENV = f"LCA_{LEGACY_WORK_SERVER_ENV}"


def work_plugin_dir() -> Path:
    """Host-bound lca_harness tool plugin directory (repo-relative)."""
    return TOOLS / WORK_SERVER


def work_server() -> str:
    name = ((os.environ.get(WORK_SERVER_ENV) or "").strip()
            or (os.environ.get(LEGACY_WORK_SERVER_ENV) or "").strip()
            or WORK_SERVER)
    if name != WORK_SERVER:
        raise ValueError(f"unknown work server: {name!r}")
    return name


def submit_tool() -> str:
    return "mcp__lca_harness__submit"



def node_uses_run_deliverables(node_or_id) -> bool:
    """bom-extract tiers keep deliverables under ``runs/_run/artifacts/`` (per workflow run)."""
    nid = node_or_id if isinstance(node_or_id, str) else getattr(node_or_id, "id", "")
    return str(nid).startswith("bom-extract-")


def run_deliverables_root(workspace: Path) -> Path:
    return workspace / RUN_DELIVERABLES_REL


def produce_target(workspace: Path, node_or_id, rel: str) -> Path:
    if node_uses_run_deliverables(node_or_id):
        return run_deliverables_root(workspace) / rel
    return workspace / "artifacts" / rel


def produce_write_glob(workspace: Path, node_or_id, rel: str) -> str:
    target = produce_target(workspace, node_or_id, rel)
    base = target.parent if target.suffix else target
    return str(base) + "/**"


def artifacts_root_for_submit(workspace: Path, node_or_id) -> Path:
    if node_uses_run_deliverables(node_or_id):
        return run_deliverables_root(workspace)
    return workspace / "artifacts"


def bom_extract_knowledge_read_paths(root: Path) -> list[str]:
    """Allowlisted knowledge bodies for bom-extract (no README.md index files)."""
    inputs = root / KNOWLEDGE / "inputs"
    if not inputs.is_dir():
        return []
    out: list[str] = []
    for path in sorted(inputs.iterdir()):
        if path.is_file() and path.name.casefold() != "readme.md":
            out.append(str(path))
    return out


# Upload notes store written by the GUI (PUT /api/references/{name}/note → plan_form._write_notes).
KNOWLEDGE_INPUTS = KNOWLEDGE / "inputs"
KNOWLEDGE_NOTES_NAME = "reference-notes.json"


def knowledge_upload_notes(root: Path) -> dict[str, str]:
    """Non-empty upload notes from ``harness/knowledge/inputs/reference-notes.json``.

    Keys follow ``plan_form._note_key``: knowledge-type files use their path relative to
    ``harness/knowledge/inputs/`` (e.g. ``reference.md``). Unreadable/invalid store → ``{}``.
    """
    path = root / KNOWLEDGE_INPUTS / KNOWLEDGE_NOTES_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v.strip() for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and v.strip()}


# Host lock 3: openLCA writes only inside this category (single definition).
from harness.tools.shared.control_openlca.category import (  # noqa: E402
    OPENLCA_PROJECT_CATEGORY,  # noqa: E402,F401
)


def node_dir(workspace: Path, node: str) -> Path:
    return workspace / "runs" / node


def node_checklist_dir(workspace: Path) -> Path:
    """Per workflow-run checklist store (under ``runs/_run/``; cleared on prepare_fresh)."""
    return workspace / "runs" / "_run" / "checklists"


def node_checklist_path(workspace: Path, node_run_key: str) -> Path:
    return node_checklist_dir(workspace) / f"{node_run_key}.json"


def node_checklist_write_glob(workspace: Path) -> str:
    """PathGuard write root for run checklists (directory, not the contract file path)."""
    return str(node_checklist_dir(workspace)) + "/**"


def node_feedback_dir(workspace: Path, node_run_key: str, node_id: str | None = None) -> Path:
    """Host rework files.

    bom-extract: ``runs/_run/feedback/<run_key>/`` (cleared with ``runs/_run`` on prepare_fresh).
    LCA formal nodes: ``runs/<run_key>/feedback/`` (kept under per-node dir for resume).
    """
    nid = node_id if node_id is not None else node_run_key
    if node_uses_run_deliverables(nid):
        return workspace / RUN_FEEDBACK_REL / node_run_key
    return node_dir(workspace, node_run_key) / "feedback"


def node_feedback_path(
    workspace: Path, node_run_key: str, round_no: int, node_id: str | None = None
) -> Path:
    return node_feedback_dir(workspace, node_run_key, node_id) / f"round_{int(round_no)}.md"


def node_feedback_read_glob(workspace: Path, node) -> str:
    return str(node_feedback_dir(workspace, node.run_key, node.id)) + "/**"


def run_agent_work_dir(workspace: Path, node_run_key: str, agent: str) -> Path:
    """Per-run agent intermediates (notes, drafts); not host status/feedback under ``runs/<node>/``."""
    return workspace / RUN_NOTES_REL / node_run_key / agent


def run_agent_notes_path(workspace: Path, node_run_key: str, agent: str) -> Path:
    return run_agent_work_dir(workspace, node_run_key, agent) / "notes.md"


def agent_intermediate_write_glob(workspace: Path, node, node_run_key: str, agent_key: str) -> str:
    if node_uses_run_deliverables(node):
        return str(run_agent_work_dir(workspace, node_run_key, agent_key)) + "/**"
    return str(node_dir(workspace, node_run_key) / agent_key) + "/**"


def orch_dirs() -> tuple[Path, ...]:
    return ORCH_SCAN_DIRS


def node_dirs() -> tuple[Path, ...]:
    return NODE_SCAN_DIRS


_EXTRA_SPEC_SCAN_DIRS: list[Path] = []


def append_spec_scan_dirs(rel: Path | str) -> None:
    """Test-only hook: extra directories scanned for spec packages (repo-root-relative)."""
    _EXTRA_SPEC_SCAN_DIRS.append(Path(rel))


def reset_extra_spec_scan_dirs() -> None:
    _EXTRA_SPEC_SCAN_DIRS.clear()


def spec_scan_dirs() -> tuple[Path, ...]:
    return SPEC_SCAN_DIRS + tuple(_EXTRA_SPEC_SCAN_DIRS)


def spec_dirs() -> tuple[Path, ...]:
    return spec_scan_dirs()


def results_area_dir(workspace: Path, node_id: str, agent: str, node_or_id=None) -> Path:
    root = artifacts_root_for_submit(workspace, node_or_id or node_id)
    return root / "_results" / getattr(node_or_id, "run_key", node_id) / agent


def results_area_write_glob(workspace: Path, node_id: str, agent: str, node_or_id=None) -> str:
    return str(results_area_dir(workspace, node_id, agent, node_or_id)) + "/**"


def result_snapshot_path(workspace: Path, node_run_key: str, round_no: int, agent: str, sha8: str) -> Path:
    return node_dir(workspace, node_run_key) / "results" / f"{int(round_no)}-{agent}-{sha8}.json"
