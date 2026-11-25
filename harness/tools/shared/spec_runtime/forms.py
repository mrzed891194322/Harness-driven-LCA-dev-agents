"""Delivery form helpers — P3/P5: workspace + receipt (§3.2, §3.6.3 step 6)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import Node, Spec

from harness.tools.shared.spec_runtime.api import Finding, OutputReaders

_REV = re.compile(r"\.rev\d+(?=\.|/|$)")


def _norm(entry: str, root: str) -> str:
    p = entry.strip()
    if root and p.startswith(root.rstrip("/") + "/"):
        p = p[len(root.rstrip("/")) + 1 :]
    for pre in (
        "./",
        "workspace/artifacts/",
        "artifacts/",
        "workspace/runs/_run/artifacts/",
        "runs/_run/artifacts/",
    ):
        if p.startswith(pre):
            p = p[len(pre) :]
    return p.strip("/")


def run_form_checks(
    form: str,
    *,
    outcome_meta: dict[str, Any],
    payload: dict[str, Any],
    ctx: dict[str, Any],
    check_files: bool = True,
) -> list[Finding]:
    """Step 6: morphology framework checks for ``delivers`` outcomes only."""
    if not outcome_meta.get("delivers"):
        return []
    findings: list[Finding] = []
    root = str(ctx.get("artifacts_root") or "")
    if form == "workspace" and check_files:
        from harness.tools.shared.spec_runtime.evaluate import workspace_schema_findings

        workspace = ctx.get("workspace")
        node = ctx.get("node")
        specs = ctx.get("specs") or {}
        if workspace is not None and node is not None and specs:
            findings.extend(
                workspace_schema_findings(Path(workspace), node, specs)  # type: ignore[arg-type]
            )
    if form == "receipt" and "artifacts" in payload:
        given = {_norm(str(a), root) for a in (payload.get("artifacts") or [])}
        for prod in ctx.get("produces") or []:
            rel = _norm(str(prod.get("path") or ""), root)
            if rel and rel not in given and not any(g == rel or g.startswith(rel + "/") for g in given):
                findings.append(
                    Finding("artifacts_incomplete", "gate", f"artifacts 必须列出全部交付物：缺少 {rel}")
                )
    return findings


def workspace_output_readers(
    workspace: Path,
    node: Node,
    spec: Spec,
    *,
    escape: bool = False,
) -> dict[str, OutputReaders]:
    """Map output slot → read-only accessor for workspace deliveries."""
    out: dict[str, OutputReaders] = {}
    for prod in node.produces:
        target = layout.produce_target(workspace, node, prod.path)
        slot = (getattr(prod, "output", "") or "main").strip() or "main"
        out[slot] = OutputReaders(root=target, slot=slot, disabled=escape)
    return out