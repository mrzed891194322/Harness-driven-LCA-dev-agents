"""Legacy YAML spec.checks adapter (§3.6.5)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import Node, Spec

from harness.tools.shared.spec_runtime.api import CheckContext, Finding


def _finding_from_msg(msg: str, *, default_code: str = "legacy_check") -> Finding:
    return Finding(default_code, "block", msg)


def run_legacy_checks(
    ctx: CheckContext,
    *,
    resolve_runner=None,
) -> list[Finding]:
    """Execute legacy checks[] via the host runner registry."""
    from backend.workflow.checks import _resolve_runner as default_resolver

    runner_lookup = resolve_runner or default_resolver
    node: Node = ctx.node
    specs = ctx.specs
    workspace: Path = ctx.workspace
    artifacts = workspace / "artifacts"
    findings: list[Finding] = []
    ran: set[str] = set()
    for prod in node.produces:
        spec: Spec | None = specs.get(prod.spec)
        if spec is None or spec.format != "legacy" or not spec.checks:
            continue
        if spec.id in ran:
            continue
        ran.add(spec.id)
        target = layout.produce_target(workspace, node, prod.path)
        for raw in spec.checks:
            if not isinstance(raw, dict):
                findings.append(_finding_from_msg(f"{prod.path}: check 必须是 object，收到 {type(raw).__name__}"))
                continue
            cid = raw.get("id") or raw.get("check") or raw.get("entry")
            if not cid:
                findings.append(_finding_from_msg(f"{prod.path}: check 缺少 id"))
                continue
            runner = runner_lookup(raw)
            if runner is None:
                findings.append(_finding_from_msg(f"{prod.path}: 未知 check id={cid!r}"))
                continue
            severity = raw.get("severity", "block")
            try:
                got = runner(target, raw, artifacts=artifacts, produce_path=prod.path, node=node)
            except TypeError:
                try:
                    got = runner(target, raw, artifacts=artifacts, produce_path=prod.path)
                except TypeError:
                    got = runner(target, raw)
            except Exception as exc:  # noqa: BLE001 — surface to host feedback
                findings.append(
                    Finding("check_crashed", "block", f"{prod.path} check {cid}: 执行失败：{type(exc).__name__}: {exc}")
                )
                continue
            for msg in got or []:
                sev: Any = "block" if severity == "block" else ("warn" if severity == "warn" else "block")
                findings.append(Finding(str(cid), sev, str(msg)))
    if ctx.purpose == "review_approve" and ctx.review_approve_fn is not None:
        extra = ctx.review_approve_fn(workspace, node, specs)
        for msg in extra:
            findings.append(Finding("review_claims_gate", "block", str(msg)))
    for reader in ctx.outputs.values():
        findings.extend(reader.consume_mutations())
    return findings