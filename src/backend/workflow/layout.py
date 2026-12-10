"""Fixed v6 layout constants (harness-arch-v6 §2, §4.5, D23–D25).

Workflow packages: ``harness/workflows/<id>/workflow.yaml`` + ``nodes/<node>/node.yaml`` +
``nodes/<node>/agents/<agent>.yaml``. Specs: ``harness/specs/message/`` (the one message spec) and
product packages ``harness/specs/<id>/``. Runs: ``workspace/runs/<workflow>/<node>[@rev<k>]/``; each agent
owns ``<agent>/`` there, host message records live in ``messages/`` (D22, O6).

External inputs land under ``workspace/input/`` each fresh start (D23/D24/D25): fixed knowledge,
uploads from ``.local/input-staging/``, plan from ``.local/plan/``, and (revise-lca) previous artifacts.
"""
from __future__ import annotations

import json
from pathlib import Path

HARNESS_DIRS = ("rules", "specs", "knowledge", "tools", "workflows")
RULES_GLOBAL = Path("harness/rules/global")
RULES = Path("harness/rules")
SPECS = Path("harness/specs")
MESSAGE_SPEC = SPECS / "message"
KNOWLEDGE = Path("harness/knowledge")  # fixed-knowledge source only (D25)
TOOLS = Path("harness/tools")
WORKFLOWS = Path("harness/workflows")
WORKFLOW_FILE = "workflow.yaml"
NODE_FILE = "node.yaml"

SPEC_SCAN_DIRS: tuple[Path, ...] = (SPECS,)

WORKSPACE = Path("workspace")
ARTIFACTS = WORKSPACE / "artifacts"
INPUT = WORKSPACE / "input"
PLAN_DIR = INPUT / "plan"
INPUT_KNOWLEDGE = INPUT / "knowledge"
INPUT_KNOWLEDGE_STANDARD = INPUT_KNOWLEDGE / "standard"
INPUT_KNOWLEDGE_UPLOADS = INPUT_KNOWLEDGE / "uploads"
INPUT_BOM = INPUT / "bom"
INPUT_LCI = INPUT / "lci"
INPUT_SPECS = INPUT / "specs"
INPUT_TOOLS = INPUT / "tools"
INPUT_PREVIOUS = INPUT / "previous"
RUNS = WORKSPACE / "runs"
RUN_META = RUNS / "_run"
MESSAGES = "messages"

# Workspace-external sources (D24/D25)
LOCAL = Path(".local")
PLAN_SOURCE = LOCAL / "plan"
INPUT_STAGING = LOCAL / "input-staging"
STAGING_KNOWLEDGE = INPUT_STAGING / "knowledge"
STAGING_BOM = INPUT_STAGING / "bom"
STAGING_LCI = INPUT_STAGING / "lci"
STAGING_PREVIOUS = INPUT_STAGING / "previous"
STAGING_SETTINGS = INPUT_STAGING / "settings.json"
STAGING_NOTES_NAME = "reference-notes.json"

# Host-bound system tool server (D20): send / deliver / node_status (+ writer helpers).
CONTROL_SERVER = "harness_control"
CONTROL_TOOLS = ("send", "deliver", "node_status")

# Upload notes store (GUI PUT /api/references/{name}/note → plan_form); now under staging (D25).
KNOWLEDGE_NOTES_NAME = STAGING_NOTES_NAME


def control_plugin_dir() -> Path:
    return TOOLS / CONTROL_SERVER


def control_tool(name: str) -> str:
    return f"mcp__{CONTROL_SERVER}__{name}"


def workflow_dir(root: Path, workflow: str) -> Path:
    return root / WORKFLOWS / workflow


def workflow_file(root: Path, workflow: str) -> Path:
    return workflow_dir(root, workflow) / WORKFLOW_FILE


def node_config_dir(root: Path, workflow: str, node: str) -> Path:
    return workflow_dir(root, workflow) / "nodes" / node


def agent_file(root: Path, workflow: str, node: str, agent: str) -> Path:
    return node_config_dir(root, workflow, node) / "agents" / f"{agent}.yaml"


def produce_target(workspace: Path, rel: str) -> Path:
    return workspace / "artifacts" / rel


def run_key(workflow: str, node_run_key: str) -> str:
    """``full-lca/lca-mapping@rev1``: the per-workflow runs key (D22, O6)."""
    return f"{workflow}/{node_run_key}"


def node_dir(workspace: Path, key: str) -> Path:
    """``key`` is ``<workflow>/<node>[@rev<k>]`` (see ``Node.run_path``)."""
    return workspace / "runs" / key


def agent_dir(workspace: Path, key: str, agent: str) -> Path:
    return node_dir(workspace, key) / agent


def messages_dir(workspace: Path, key: str) -> Path:
    return node_dir(workspace, key) / MESSAGES


def message_files_dir(workspace: Path, key: str) -> Path:
    return messages_dir(workspace, key) / "files"


def node_feedback_dir(workspace: Path, key: str) -> Path:
    """Host-written ``<check_failure>`` rounds; inside host-owned ``messages/`` (no extra reserved id)."""
    return messages_dir(workspace, key) / "check_failures"


def node_feedback_path(workspace: Path, key: str, round_no: int) -> Path:
    return node_feedback_dir(workspace, key) / f"round_{int(round_no)}.md"


def resolve_require(workspace: Path, rel: str) -> Path:
    """Map a ``requires`` entry to its absolute path (D23/D24).

    ``plan/...`` → ``workspace/input/plan/...``;
    ``previous/...`` → ``workspace/input/previous/...``;
    everything else → ``workspace/artifacts/...``.
    """
    text = (rel or "").replace("\\", "/").lstrip("/")
    if text == "plan" or text.startswith("plan/"):
        return workspace / "input" / text
    if text == "previous" or text.startswith("previous/"):
        return workspace / "input" / text
    return workspace / "artifacts" / text


def knowledge_upload_notes(root: Path) -> dict[str, str]:
    """Non-empty upload notes from staging ``reference-notes.json`` (D25)."""
    path = root / INPUT_STAGING / STAGING_NOTES_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v).strip() for k, v in data.items() if str(v).strip()}

from harness.tools.shared.control_openlca.category import (  # noqa: E402
    OPENLCA_PROJECT_CATEGORY,  # noqa: E402,F401
)

_EXTRA_SPEC_SCAN_DIRS: list[Path] = []


def append_spec_scan_dirs(rel: Path | str) -> None:
    """Test-only hook: extra directories scanned for spec packages (repo-root-relative)."""
    _EXTRA_SPEC_SCAN_DIRS.append(Path(rel))


def reset_extra_spec_scan_dirs() -> None:
    _EXTRA_SPEC_SCAN_DIRS.clear()


def spec_scan_dirs() -> tuple[Path, ...]:
    return SPEC_SCAN_DIRS + tuple(_EXTRA_SPEC_SCAN_DIRS)


_EXTRA_WORKFLOW_DIRS: list[Path] = []


def append_workflow_dirs(rel: Path | str) -> None:
    """Test-only hook: extra directories holding workflow packages (repo-root-relative)."""
    _EXTRA_WORKFLOW_DIRS.append(Path(rel))


def reset_extra_workflow_dirs() -> None:
    _EXTRA_WORKFLOW_DIRS.clear()


def workflow_scan_dirs() -> tuple[Path, ...]:
    return (WORKFLOWS,) + tuple(_EXTRA_WORKFLOW_DIRS)


# Host lock: openLCA writes only inside this category (single definition).
from harness.tools.shared.control_openlca.category import (  # noqa: E402
    OPENLCA_PROJECT_CATEGORY,  # noqa: E402,F401
)

_EXTRA_SPEC_SCAN_DIRS: list[Path] = []


def append_spec_scan_dirs(rel: Path | str) -> None:
    """Test-only hook: extra directories scanned for spec packages (repo-root-relative)."""
    _EXTRA_SPEC_SCAN_DIRS.append(Path(rel))


def reset_extra_spec_scan_dirs() -> None:
    _EXTRA_SPEC_SCAN_DIRS.clear()


def spec_scan_dirs() -> tuple[Path, ...]:
    return SPEC_SCAN_DIRS + tuple(_EXTRA_SPEC_SCAN_DIRS)


_EXTRA_WORKFLOW_DIRS: list[Path] = []


def append_workflow_dirs(rel: Path | str) -> None:
    """Test-only hook: extra directories holding workflow packages (repo-root-relative)."""
    _EXTRA_WORKFLOW_DIRS.append(Path(rel))


def reset_extra_workflow_dirs() -> None:
    _EXTRA_WORKFLOW_DIRS.clear()


def workflow_scan_dirs() -> tuple[Path, ...]:
    return (WORKFLOWS,) + tuple(_EXTRA_WORKFLOW_DIRS)
