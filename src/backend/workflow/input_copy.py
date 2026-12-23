"""Copy external inputs into ``workspace/input/`` after a fresh wipe (D23/D24/D25).

Sources live outside the workspace:
- fixed knowledge: ``harness/knowledge/`` → ``input/knowledge/standard/`` (toggle)
- uploads: ``.local/input-staging/{knowledge,bom,lci}/`` → ``input/knowledge/uploads|bom|lci``
- notes: ``.local/input-staging/reference-notes.json`` → ``input/reference-notes.json``
  (keys are paths relative to ``input/``)
- previous artifacts (revision workflows): ``.local/input-staging/previous/`` → ``input/previous/``
- plan: ``.local/plan/<plan_file>`` → ``input/plan/``
- referenced spec templates / tool skills → ``input/specs|tools/``
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from backend.workflow import layout

_SKIP_NAMES = {".git", "__pycache__", ".DS_Store"}
# Not fixed knowledge: repo docs/.gitignore and legacy upload dirs (moved to .local/input-staging).
FIXED_KNOWLEDGE_EXCLUDE = frozenset({".gitignore", "README.md", "inputs", "uploads"})
_NOTE_KEY_PREFIXES = ("knowledge/", "bom/", "lci/", "previous/", "plan/")
_HARNESS_PATH = re.compile(
    r"(?:^|[`\"'\s(])(harness/(?:specs|tools)/[A-Za-z0-9_./\-]+)"
)


def _normalize_reference_notes(path: Path) -> dict[str, str]:
    """Rewrite staging notes so keys are relative to workspace/input/."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    out: dict[str, str] = {}
    for raw_key, raw_value in payload.items():
        if not isinstance(raw_key, str) or not isinstance(raw_value, str):
            continue
        text = raw_value.strip()
        if not text:
            continue
        key = raw_key.replace("\\", "/").lstrip("/")
        if not key.startswith(_NOTE_KEY_PREFIXES):
            key = f"knowledge/uploads/{key}"
        out[key] = text
    return out


def load_fixed_knowledge_enabled(root: Path) -> bool:
    """User toggle: whether to copy ``harness/knowledge`` on fresh start (default on)."""
    path = root / layout.STAGING_SETTINGS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return True
    if not isinstance(data, dict):
        return True
    value = data.get("fixed_knowledge")
    if isinstance(value, bool):
        return value
    if isinstance(value, dict) and "enabled" in value:
        return bool(value["enabled"])
    return True


def save_fixed_knowledge_enabled(root: Path, enabled: bool) -> bool:
    path = root / layout.STAGING_SETTINGS
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            data = existing
    except (OSError, UnicodeError, ValueError):
        pass
    data["fixed_knowledge"] = {"enabled": bool(enabled)}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return bool(enabled)


def ensure_staging_dirs(root: Path) -> None:
    for rel in (
        layout.STAGING_KNOWLEDGE,
        layout.STAGING_BOM,
        layout.STAGING_LCI,
        layout.STAGING_PREVIOUS,
        layout.PLAN_SOURCE,
    ):
        (root / rel).mkdir(parents=True, exist_ok=True)


def _copy_tree(src: Path, dest: Path, *, exclude_names: set[str] | None = None) -> int:
    """Copy files under ``src`` into ``dest``. Skip symlinks. Return file count."""
    if not src.is_dir():
        return 0
    exclude = _SKIP_NAMES | (exclude_names or set())
    count = 0
    dest.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.rglob("*")):
        if path.is_symlink():
            continue
        rel = path.relative_to(src)
        if any(part in exclude for part in rel.parts):
            continue
        target = dest / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if not path.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def _collect_referenced_paths(root: Path, workflow_id: str) -> tuple[set[Path], set[Path]]:
    """Return (spec template files, tool skill files) referenced by the workflow package."""
    from backend.workflow.config import load_workflow
    from harness.tools._adapter import resolve_plugins

    wf, nodes = load_workflow(root, workflow_id)
    texts: list[str] = []
    spec_ids: set[str] = set()
    tool_ids: set[str] = set()

    # Message prompts (injected, not copied) — still scan for path mentions.
    msg = root / layout.MESSAGE_SPEC / "prompts"
    if msg.is_dir():
        for path in msg.glob("*.md"):
            texts.append(_read_text(path))

    for node in (nodes.values() if isinstance(nodes, dict) else nodes):
        spec_ids.add(node.produces.spec)
        for agent_id in node.all_agents:
            agent = node.agent(agent_id)
            if agent.prompt:
                texts.append(agent.prompt)
            if agent.tools and agent.kind != "orchestrator":
                tool_ids.update(agent.tools)
        for rel in node.inject:
            rule = root / "harness" / rel if not rel.startswith("harness/") else root / rel
            # inject entries are like rules/lca/method.yaml
            candidate = root / "harness" / rel
            if not candidate.is_file():
                candidate = root / rel
            texts.append(_read_text(candidate))

    for spec_id in sorted(spec_ids):
        package = root / layout.SPECS / spec_id
        prompt = package / "prompt.md"
        texts.append(_read_text(prompt))
        # Always include the package's own template/ when present (prompt names them).
        template_dir = package / "template"
        if template_dir.is_dir():
            for path in template_dir.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    pass  # collected below via set

    # Scan texts for harness/specs/.../template and harness/tools/.../skills
    spec_files: set[Path] = set()
    skill_files: set[Path] = set()
    for text in texts:
        for match in _HARNESS_PATH.finditer(text):
            rel = re.sub(r"[`'\").,;:]+$", "", match.group(1))
            path = root / rel
            if "/template/" in rel or rel.endswith("/template") or "/template" in rel:
                if path.is_file():
                    spec_files.add(path)
                elif path.is_dir():
                    for child in path.rglob("*"):
                        if child.is_file() and not child.is_symlink():
                            spec_files.add(child)
            if "/skills/" in rel or rel.endswith("/skills"):
                if path.is_file():
                    skill_files.add(path)
                elif path.is_dir():
                    for child in path.rglob("*"):
                        if child.is_file() and not child.is_symlink():
                            skill_files.add(child)

    # Spec templates for every produces.spec (K5: copy template/)
    for spec_id in sorted(spec_ids):
        template_dir = root / layout.SPECS / spec_id / "template"
        if template_dir.is_dir():
            for child in template_dir.rglob("*"):
                if child.is_file() and not child.is_symlink():
                    spec_files.add(child)

    # Tool package skills for mounted tools
    for plugin in resolve_plugins(root, sorted(tool_ids)):
        skills = plugin.root / "skills"
        if skills.is_dir():
            for child in skills.rglob("*"):
                if child.is_file() and not child.is_symlink():
                    skill_files.add(child)

    return spec_files, skill_files


def _copy_referenced(root: Path, workspace: Path, workflow_id: str) -> dict[str, int]:
    spec_files, skill_files = _collect_referenced_paths(root, workflow_id)
    specs_dest = workspace / "input" / "specs"
    tools_dest = workspace / "input" / "tools"
    spec_count = 0
    tool_count = 0
    for path in sorted(spec_files):
        try:
            rel = path.relative_to(root / layout.SPECS)
        except ValueError:
            continue
        # rel like lca-bom/template/bom.schema.json → input/specs/lca-bom/template/...
        target = specs_dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        spec_count += 1
    for path in sorted(skill_files):
        try:
            rel = path.relative_to(root / layout.TOOLS)
        except ValueError:
            continue
        # rel like bom_claims_check/skills/... → input/tools/bom_claims_check/skills/...
        target = tools_dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        tool_count += 1
    return {"specs": spec_count, "tools": tool_count}


def copy_inputs_for_run(
    root: Path,
    workspace: Path,
    *,
    workflow_id: str,
    plan_file: str,
    plan_text: str | None = None,
) -> dict[str, Any]:
    """Populate ``workspace/input/`` from workspace-external sources. Target must already be empty."""
    ensure_staging_dirs(root)
    counts: dict[str, Any] = {}

    # Uploaded knowledge → input/knowledge/uploads/
    counts["knowledge_uploads"] = _copy_tree(
        root / layout.STAGING_KNOWLEDGE,
        workspace / "input" / "knowledge" / "uploads",
    )
    # Notes sit at workspace/input/reference-notes.json; keys are paths under input/
    notes_src = root / layout.INPUT_STAGING / layout.STAGING_NOTES_NAME
    if notes_src.is_file():
        dest = workspace / "input" / layout.STAGING_NOTES_NAME
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            json.dumps(_normalize_reference_notes(notes_src), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        counts["reference_notes"] = 1
    else:
        counts["reference_notes"] = 0

    # Fixed knowledge (toggle). Exclude documentation files (.gitignore, README.md) and the old
    # upload dirs (`inputs/`, `uploads/`) that moved to staging (plan §2.1.9 line 530, S3).
    if load_fixed_knowledge_enabled(root):
        counts["knowledge_standard"] = _copy_tree(
            root / layout.KNOWLEDGE,
            workspace / "input" / "knowledge" / "standard",
            exclude_names=set(FIXED_KNOWLEDGE_EXCLUDE),
        )
    else:
        counts["knowledge_standard"] = 0

    counts["bom"] = _copy_tree(root / layout.STAGING_BOM, workspace / "input" / "bom")
    counts["lci"] = _copy_tree(root / layout.STAGING_LCI, workspace / "input" / "lci")

    plan_count = 0
    src_plan = root / layout.PLAN_SOURCE / plan_file
    # Pin the submitted draft even if the editor saves a new version during launch.
    if plan_text is not None or (src_plan.is_file() and not src_plan.is_symlink()):
        dest = workspace / "input" / "plan" / plan_file
        dest.parent.mkdir(parents=True, exist_ok=True)
        if plan_text is not None:
            dest.write_text(plan_text, encoding="utf-8")
        else:
            shutil.copy2(src_plan, dest)
        plan_count = 1
    counts["plan"] = plan_count

    from backend.workflow.config import load_workflow

    _, nodes = load_workflow(root, workflow_id)
    needs_previous = any(
        (req == "previous" or req.startswith("previous/"))
        for node in (nodes.values() if isinstance(nodes, dict) else nodes)
        for req in node.requires
    )
    if needs_previous:
        counts["previous"] = _copy_tree(
            root / layout.STAGING_PREVIOUS,
            workspace / "input" / "previous",
        )
    else:
        counts["previous"] = 0

    referenced = _copy_referenced(root, workspace, workflow_id)
    counts.update(referenced)
    return counts
