"""Host-side checks (harness-arch-v6 §6.1, §7.2): ``requires`` preflight and the product gate.

The product gate is the one entry the host runs on ``deliver exit=submit`` (I1): resolve this node's
``produces.slots`` (rev applied) and its spec ``inputs``, then ``spec_runtime.check_product``.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from backend.workflow.config import Node, load_spec
from harness.tools.shared.spec_runtime.api import GateResult
from harness.tools.shared.spec_runtime.product import check_product


def _parse_error(path: Path) -> str | None:
    suffix = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"无法读取：{exc}"
    if not text.strip():
        return "文件为空"
    try:
        if suffix == ".json":
            json.loads(text)
        elif suffix in (".yaml", ".yml"):
            yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        return f"无法解析：{exc}"
    return None


def check_path(path: Path) -> str | None:
    """None when ``path`` is a usable artifact; otherwise a reason."""
    if not path.exists():
        return "不存在"
    if path.is_dir():
        files = [p for p in path.rglob("*") if p.is_file()]
        if not files:
            return "目录为空"
        for file in files:
            reason = _parse_error(file)
            if reason:
                return f"{file.name} {reason}"
        return None
    return _parse_error(path)


def _nonempty_error(path: Path) -> str | None:
    """Exists + non-empty only (no structural parse). Used for freeform plan text."""
    if not path.exists():
        return "不存在"
    if path.is_dir():
        files = [p for p in path.rglob("*") if p.is_file()]
        if not files:
            return "目录为空"
        for file in files:
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                return f"{file.name} 无法读取：{exc}"
            if not text.strip():
                return f"{file.name} 文件为空"
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"无法读取：{exc}"
    if not text.strip():
        return "文件为空"
    return None


def requires_errors(artifacts: Path, node: Node, plan_required: bool = True,
                    workspace: Path | None = None) -> list[str]:
    """Plan under input/plan may be NL query or form YAML; inject reads it as text.

    ``plan/...`` and ``previous/...`` resolve under ``workspace/input/``; other requires
    stay under ``artifacts/`` (D23/D24). Do not yaml.safe_load plan files here.
    """
    from backend.workflow import layout

    ws = workspace or artifacts.parent
    errors = []
    if plan_required:
        reason = _nonempty_error(ws / "input" / "plan")
        if reason:
            errors.append(f"requires plan: {reason}")
    for rel in node.requires:
        reason = check_path(layout.resolve_require(ws, rel))
        if reason:
            errors.append(f"requires {rel}: {reason}")
    return errors


def slot_paths(workspace: Path, node: Node) -> dict[str, Path]:
    """Absolute paths of this queue item's slots (rev already applied by ``revisions.at_rev``)."""
    art = workspace / "artifacts"
    return {slot: art / rel for slot, rel in node.produces.slots.items()}


def product_gate(root: Path, workspace: Path, node: Node, inputs: dict[str, Path | None] | None = None,
                 *, checks: bool = True) -> GateResult:
    spec = load_spec(root, node.produces.spec)
    return check_product(root, spec, outputs=slot_paths(workspace, node), inputs=dict(inputs or {}),
                         workspace=workspace, repo_root=root, checks=checks)


def gate_errors(gate: GateResult) -> list[str]:
    return [f.msg for f in gate.items if f.severity in ("block", None)]
