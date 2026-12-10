"""Read-only view of the harness YAML for the /harness page (I-21, harness-arch-v6).

Three sections: rules, specs, workflows (each workflow package: workflow.yaml, node.yaml, agents/*.yaml).
Each file comes back with its parsed fields, the raw text, and the load error (message + line) if the
real loader rejects it. Nothing is written.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from backend.workflow import config, layout

_LINE = re.compile(r"\.ya?ml:(\d+)(?::\d+)?")

SECTIONS = (
    ("rules", "全局规则"),
    ("specs", "规格"),
    ("workflows", "工作流"),
)


def _entry(root: Path, path: Path, group: str, check: Callable[[], object]) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        fields = yaml.safe_load(raw)
    except yaml.YAMLError:
        fields = None
    error = None
    try:
        check()
    except (config.ConfigError, ValueError, OSError) as exc:
        message = str(exc)
        m = _LINE.search(message)
        error = {"message": message.replace(str(root) + "/", ""), "line": int(m.group(1)) if m else None}
    return {
        "path": path.relative_to(root).as_posix(),
        "name": path.stem,
        "group": group,
        "fields": fields if isinstance(fields, dict) else None,
        "raw": raw,
        "error": error,
    }


def harness_view(root: Path) -> dict[str, Any]:
    harness = root / "harness"
    rules: list[dict[str, Any]] = []
    rules_root = harness / "rules"
    folders = [layout.RULES_GLOBAL.name] + sorted(
        p.name for p in rules_root.iterdir() if p.is_dir() and p.name not in {"global", "roles"}
    ) if rules_root.is_dir() else []
    for folder in folders:
        for path in sorted((rules_root / folder).glob("*.yaml")):
            rel = path.relative_to(harness).as_posix()
            rules.append(_entry(root, path, folder, lambda rel=rel: config.load_rule(root, rel)))
    from harness.tools.shared.spec_runtime.package import load_message_package, load_product_package, spec_kind

    spec_files: list[Path] = []
    seen_specs: set[str] = set()
    for base in layout.spec_scan_dirs():  # spec packages <dir>/<id>/spec.yaml; stem de-dupe
        folder = root / base
        for p in sorted(folder.glob("*/spec.yaml")) if folder.is_dir() else []:
            if p.parent.name not in seen_specs:
                seen_specs.add(p.parent.name)
                spec_files.append(p)

    def _spec_check(p: Path) -> object:
        if spec_kind(p.parent) == "message":
            return load_message_package(root, p.parent)
        return load_product_package(root, p.parent)

    specs = [_entry(root, p, "specs", lambda p=p: _spec_check(p)) for p in spec_files]
    workflows: list[dict[str, Any]] = []
    for wid in config.list_workflows(root):
        pkg = next(root / b / wid for b in layout.workflow_scan_dirs() if (root / b / wid / layout.WORKFLOW_FILE).is_file())
        check = lambda wid=wid: config.load_workflow(root, wid)  # noqa: E731 — whole-package load reports file:line
        workflows.append(_entry(root, pkg / layout.WORKFLOW_FILE, "workflows", check))
        for node_file in sorted(pkg.glob(f"nodes/*/{layout.NODE_FILE}")):
            workflows.append(_entry(root, node_file, f"{wid}/nodes", check))
            for agent_file in sorted((node_file.parent / "agents").glob("*.yaml")):
                workflows.append(_entry(root, agent_file, f"{wid}/{node_file.parent.name}/agents", check))
    files = {"rules": rules, "specs": specs, "workflows": workflows}
    return {
        "sections": [{"id": sid, "title": title, "files": files[sid]} for sid, title in SECTIONS],
        "errors": sum(1 for group in files.values() for f in group if f["error"]),
    }
