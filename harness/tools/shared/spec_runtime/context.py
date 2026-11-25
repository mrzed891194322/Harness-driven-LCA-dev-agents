"""Build CheckContext for host/tool evaluation (§3.6.2)."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.workflow.config import Node, Spec

from harness.tools.shared.spec_runtime.api import CheckContext, Mode, Purpose
from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.forms import workspace_output_readers


def build_check_context(
    workspace: Path,
    node: Node,
    spec: Spec,
    specs: dict[str, Spec],
    *,
    mode: Mode = "host",
    purpose: Purpose = "node_gate",
    escape: bool = False,
    repo_root: Path | None = None,
    review_approve_fn: Callable[..., list[str]] | None = None,
) -> CheckContext:
    art = workspace / "artifacts"
    form = getattr(spec, "form", None) or "workspace"
    readers = workspace_output_readers(workspace, node, spec, escape=escape) if form == "workspace" else {}
    digest = outputs_digest(workspace, node, specs)
    return CheckContext(
        mode=mode,
        repo_root=repo_root,
        purpose=purpose,
        workspace=workspace,
        artifacts_root=art,
        node=node,
        spec=spec,
        specs=specs,
        outputs=readers,
        outputs_digest=digest,
        escape=escape,
        review_approve_fn=review_approve_fn,
    )