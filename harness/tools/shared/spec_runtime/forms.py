"""Delivery form helpers — P3: workspace only (§5.5)."""
from __future__ import annotations

from pathlib import Path

from backend.workflow import layout
from backend.workflow.config import Node, Spec

from harness.tools.shared.spec_runtime.api import OutputReaders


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