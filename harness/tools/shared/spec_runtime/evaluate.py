"""P3: evaluate_outputs / node_gate only (§3.6.3 partial)."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import jsonschema
import yaml

from backend.workflow import layout
from backend.workflow.config import Node, Spec

from harness.tools.shared.spec_runtime.api import Finding, GateResult, Mode, Purpose
from harness.tools.shared.spec_runtime.context import build_check_context
from harness.tools.shared.spec_runtime.digest import declared_path_ok, outputs_digest
from harness.tools.shared.spec_runtime.legacy import run_legacy_checks

# --- preserved from backend.workflow.checks.produce_errors (replay parity) ---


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


def _check_path(path: Path) -> str | None:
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


def output_schema(spec: Spec, slot: str, repo_root: Path | None = None) -> dict | None:
    if spec.format == "legacy":
        return spec.schema_
    schema_ref = spec.outputs[slot].get("schema")
    if not schema_ref:
        return None
    primary = next((meta["schema"] for meta in spec.outputs.values()
                    if meta.get("role") == "authority" and meta.get("schema")), None)
    if schema_ref == primary:
        return spec.schema_
    from harness.tools.shared.spec_runtime.package import _rel_pkg
    from harness.tools.shared.spec_runtime.submit_tool import repo_root_from_env

    folder = (repo_root or repo_root_from_env()) / spec.path
    return json.loads(_rel_pkg(folder, schema_ref).read_text(encoding="utf-8"))


def workspace_schema_findings(
    workspace: Path, node: Node, specs: dict[str, Spec], *, repo_root: Path | None = None,
) -> list[Finding]:
    art = workspace / "artifacts"
    findings: list[Finding] = []
    for prod in node.produces:
        target = layout.produce_target(workspace, node, prod.path)
        spec = specs.get(prod.spec)
        if spec and spec.format == "package" and (
            not declared_path_ok(workspace, node, target) or
            (target.is_dir() and any(child.is_symlink() for child in target.rglob("*")))
        ):
            findings.append(Finding("produce_invalid", "block", f"交付物路径越界：{prod.path}"))
            continue
        reason = _check_path(target)
        if reason:
            findings.append(Finding("produce_invalid", "block", f"交付物 {prod.path}: {reason}"))
            continue
        try:
            slot = getattr(prod, "output", None) or "main"
            schema = output_schema(spec, slot, repo_root) if spec else None
        except (KeyError, ValueError, OSError) as exc:
            findings.append(Finding("schema_validation", "block", f"{prod.path}: {exc}"))
            continue
        if schema is None:
            continue
        files = [target] if target.is_file() else sorted(target.rglob("*.json"))
        for file in files:
            if file.suffix.lower() != ".json":
                continue
            data = json.loads(file.read_text(encoding="utf-8"))
            for err in jsonschema.Draft202012Validator(schema).iter_errors(data):
                where = "/".join(str(p) for p in err.absolute_path) or "(根)"
                try:
                    rel = file.relative_to(art)
                except ValueError:
                    rel = file.relative_to(workspace)
                findings.append(Finding("schema_validation", "block", f"{rel} {where}: {err.message}"))
    if not findings:
        findings.extend(derived_findings(workspace, node, specs, repo_root))
    return findings


def derived_findings(workspace, node, specs, repo_root, records=None):
    from harness.tools.shared.spec_runtime.render_check import render_consistency
    from harness.tools.shared.spec_runtime.submit_tool import repo_root_from_env

    findings = []
    for prod in node.produces:
        spec = specs.get(prod.spec)
        slot = getattr(prod, "output", None) or "main"
        output = (spec.outputs.get(slot) or {}) if spec else {}
        if output.get("role") != "derived" or not output.get("render"):
            continue
        paths = {p.output or "main": layout.produce_target(workspace, node, p.path)
                 for p in node.produces if p.spec == prod.spec}
        try:
            if not all(declared_path_ok(workspace, node, p) for p in paths.values()):
                raise ValueError("derived output or input outside declared artifact path")
            findings.extend(render_consistency(repo_root or repo_root_from_env(), spec, slot, paths, records))
        except Exception as exc:
            findings.append(Finding("render_invalid", "block", f"{slot}: {exc}"))
    return findings


def _findings_to_strings(findings: list[Finding]) -> list[str]:
    return [f.msg for f in findings]


def evaluate_outputs(
    workspace: Path,
    node: Node,
    specs: dict[str, Spec],
    *,
    mode: Mode = "host",
    purpose: Purpose = "node_gate",
    schema: bool = True,
    checks: bool = True,
    escape: bool = False,
    repo_root: Path | None = None,
    review_approve_fn: Callable[..., list[str]] | None = None,
) -> list[str]:
    """Host/tool workspace gate: schema + legacy checks (§5.5 P3)."""
    findings: list[Finding] = []
    if schema:
        findings.extend(workspace_schema_findings(workspace, node, specs, repo_root=repo_root))
    if checks:
        primary_spec = None
        for prod in node.produces:
            primary_spec = specs.get(prod.spec)
            if primary_spec is not None:
                break
        if primary_spec is not None:
            ctx = build_check_context(
                workspace,
                node,
                primary_spec,
                specs,
                repo_root=repo_root,
                mode=mode,
                purpose=purpose,
                escape=escape,
                review_approve_fn=review_approve_fn,
            )
            findings.extend(run_legacy_checks(ctx, resolve_runner=None))
    return _findings_to_strings(findings)


def node_gate(
    workspace: Path,
    node: Node,
    specs: dict[str, Spec],
    *,
    mode: Mode = "host",
    purpose: Purpose = "node_gate",
    repo_root: Path | None = None,
    review_approve_fn: Callable[..., list[str]] | None = None,
) -> GateResult:
    findings_raw: list[Finding] = list(workspace_schema_findings(workspace, node, specs, repo_root=repo_root))
    primary_spec = next((specs.get(p.spec) for p in node.produces if specs.get(p.spec)), None)
    if primary_spec is not None:
        ctx = build_check_context(
            workspace,
            node,
            primary_spec,
            specs,
            repo_root=repo_root,
            mode=mode,
            purpose=purpose,
            review_approve_fn=review_approve_fn,
        )
        findings_raw.extend(run_legacy_checks(ctx, resolve_runner=None))
        if primary_spec.format == "package" and not findings_raw and purpose in ("validate", "review_approve", "terminal"):
            from harness.tools.shared.spec_runtime.receipt_checks import run_outcome_checks
            from harness.tools.shared.spec_runtime.submit_tool import repo_root_from_env

            try:
                for outcome, meta in primary_spec.submit["outcomes"].items():
                    if meta.get("delivers"):
                        ctx.outcome = outcome
                        findings_raw.extend(run_outcome_checks(repo_root or repo_root_from_env(), primary_spec, outcome, ctx))
            except Exception as exc:
                findings_raw.append(Finding("check_crashed", "block", str(exc)))
    digest = outputs_digest(workspace, node, specs)
    blockers = [f for f in findings_raw if f.severity == "block" or f.severity is None]
    return GateResult(block_count=len(blockers), items=findings_raw, digest=digest)