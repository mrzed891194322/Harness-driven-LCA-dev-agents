"""Delivery form helpers — P3/P5/P6: workspace + receipt + results (§3.2, §3.6.3 step 6)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, get_args

import jsonschema

from backend.workflow import layout
if TYPE_CHECKING:
    from backend.workflow.config import Node, Spec

from harness.tools.shared.spec_runtime.api import Finding, OutputReaders

DeliveryForm = Literal["workspace", "receipt", "results"]
DELIVERY_FORMS = get_args(DeliveryForm)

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
                workspace_schema_findings(Path(workspace), node, specs, repo_root=ctx.get("repo_root"))
            )
    if form in ("receipt", "workspace") and "artifacts" in payload:
        given = {_norm(str(a), root) for a in (payload.get("artifacts") or [])}
        for prod in ctx.get("produces") or []:
            rel = _norm(str(prod.get("path") or ""), root)
            if rel and rel not in given and not any(g == rel or g.startswith(rel + "/") for g in given):
                findings.append(
                    Finding("artifacts_incomplete", "gate", f"artifacts 必须列出全部交付物：缺少 {rel}")
                )
    if form == "results":
        findings.extend(_results_deliver_findings(payload, ctx, check_files))
    return findings


def _resolve_result_path(raw: str, *, results_area: str) -> Path | None:
    text = (raw or "").strip()
    if not text:
        return None
    area = Path(results_area)
    rel = Path(text)
    if rel.is_absolute():
        return rel.resolve()
    if ".." in rel.parts:
        return None
    return (area / rel).resolve()


def _path_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _results_deliver_findings(payload: dict[str, Any], ctx: dict[str, Any], check_files: bool) -> list[Finding]:
    findings: list[Finding] = []
    from backend.workflow.config import Spec

    result_path_raw = payload.get("result_path")
    if not isinstance(result_path_raw, str) or not result_path_raw.strip():
        findings.append(Finding("result_path_missing", "gate", "delivers 出口需要 result_path"))
        return findings
    area = str(ctx.get("results_area") or "")
    if not area:
        findings.append(Finding("results_area_missing", "gate", "results 形态缺少 results_area 上下文"))
        return findings
    area_path = Path(area)
    resolved = _resolve_result_path(result_path_raw, results_area=area)
    if resolved is None:
        findings.append(Finding("result_outside_area", "gate", f"result_path 无法解析：{result_path_raw!r}"))
        return findings
    if not _path_within(resolved, area_path):
        findings.append(
            Finding("result_outside_area", "gate", f"result_path 必须在结果区内：{result_path_raw!r}")
        )
        return findings
    intersect = list(ctx.get("forbidden_paths") or []) + list(ctx.get("produces") or [])
    for prod in intersect:
        prod_path = Path(str(prod.get("path") or ""))
        if not prod_path.parts:
            continue
        prod_dir = prod_path if prod_path.suffix == "" else prod_path.parent
        if resolved == prod_path or _path_within(resolved, prod_dir):
            findings.append(
                Finding("result_targets_produces", "gate", f"结果路径不得与交付物相交：{result_path_raw!r}")
            )
            return findings
        glob_base = prod_dir
        if resolved == glob_base or _path_within(resolved, glob_base):
            findings.append(
                Finding("result_targets_produces", "gate", f"结果路径落在 produces 写区内：{result_path_raw!r}")
            )
            return findings
    if not check_files:
        return findings
    if not resolved.is_file():
        findings.append(Finding("result_missing", "gate", f"结果文件不存在：{resolved}"))
        return findings
    schema: dict[str, Any] | None = ctx.get("result_schema") if isinstance(ctx.get("result_schema"), dict) else None
    spec = ctx.get("bound_spec")
    schema_rel = None
    if schema is None and isinstance(spec, Spec) and isinstance(spec.result, dict):
        schema_rel = spec.result.get("schema")
    repo = ctx.get("repo_root")
    if schema is None and schema_rel and repo is not None and isinstance(spec, Spec) and spec.path:
        schema_path = Path(repo) / spec.path / str(schema_rel)
        if schema_path.is_file():
            try:
                schema = json.loads(schema_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                findings.append(Finding("result_schema_invalid", "gate", f"结果 schema 不可读：{exc}"))
                return findings
    if schema:
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            findings.append(Finding("result_invalid_json", "gate", f"结果文件不是合法 JSON：{exc}"))
            return findings
        for err in list(jsonschema.Draft202012Validator(schema).iter_errors(data))[:10]:
            loc = "/".join(str(p) for p in err.absolute_path) or "(根)"
            findings.append(Finding("result_schema_mismatch", "gate", f"{resolved.name} {loc}: {err.message}"))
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