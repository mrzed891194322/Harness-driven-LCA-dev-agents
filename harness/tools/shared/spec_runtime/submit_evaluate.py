"""Submit evaluate kernel (§3.6.3 steps 1–5 for P4 offline diff)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import jsonschema

from harness.tools.shared.spec_runtime.api import Finding
from harness.tools.shared.spec_runtime.binding import SpecBinding

ErrorClass = Literal["none", "protocol", "gate"]
_ARRAY_FIELDS = ("artifacts", "issues")
_REV = re.compile(r"\.rev\d+(?=\.|/|$)")


@dataclass
class Decision:
    ok: bool
    error_class: ErrorClass
    findings: list[Finding] = field(default_factory=list)
    outcome: str | None = None


def _clean(raw: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in raw.items() if v not in (None, "", [])}


def coerce_stringified_arrays(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    for key in _ARRAY_FIELDS:
        value = out.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text.startswith("["):
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list):
            out[key] = parsed
    return out


def _norm(entry: str, root: str) -> str:
    p = entry.strip()
    if root and p.startswith(root.rstrip("/") + "/"):
        p = p[len(root.rstrip("/")) + 1:]
    for pre in ("./", "workspace/artifacts/", "artifacts/", "workspace/runs/_run/artifacts/", "runs/_run/artifacts/"):
        if p.startswith(pre):
            p = p[len(pre):]
    return p.strip("/")


def _produce_errors(produces: list[dict]) -> list[str]:
    errors: list[str] = []
    for item in produces:
        path = Path(item["path"])
        if path.suffix:
            if not path.is_file() or path.stat().st_size == 0:
                errors.append(f"缺少交付物或为空：{path}")
                continue
            schema = item.get("schema")
            if schema and path.suffix == ".json":
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    errors.append(f"{path} 不是合法 JSON：{exc}")
                    continue
                for err in list(jsonschema.Draft202012Validator(schema).iter_errors(data))[:10]:
                    loc = "/".join(str(p) for p in err.absolute_path) or "(根)"
                    errors.append(f"{path.name} {loc}: {err.message}")
        elif not path.is_dir() or not any(path.rglob("*")):
            errors.append(f"缺少交付目录或为空：{path}")
    return errors


def evaluate(
    binding: SpecBinding,
    raw_submit: dict[str, Any],
    context: dict[str, Any] | None = None,
    *,
    check_files: bool = True,
) -> Decision:
    ctx = context or {}
    findings: list[Finding] = []
    payload = coerce_stringified_arrays(_clean(dict(raw_submit)))
    route = binding.route_field
    route_value = payload.get(route)
    if route_value is not None and route_value not in binding.outcomes:
        allowed = sorted(binding.outcomes.keys())
        findings.append(
            Finding(
                "route_not_allowed",
                "protocol",
                f"{route} 必须是 {' | '.join(allowed)} 之一（收到 {route_value!r}）",
            )
        )
        return Decision(ok=False, error_class="protocol", findings=findings, outcome=str(route_value))
    schema = binding.input_schema
    try:
        jsonschema.Draft202012Validator(schema).validate(payload)
    except jsonschema.ValidationError as exc:
        path = "/".join(str(p) for p in exc.absolute_path) or route
        findings.append(Finding("outcome_field_missing", "protocol", f"{path}: {exc.message}"))
    route_value = payload.get(route)
    outcome_meta = binding.outcomes.get(route_value) if route_value is not None else None
    if not findings and isinstance(outcome_meta, dict):
        for key in outcome_meta.get("required") or []:
            if key not in payload:
                findings.append(Finding("outcome_field_missing", "protocol", f"缺少必填字段 {key}"))
        for key in outcome_meta.get("forbidden") or []:
            if key in payload:
                findings.append(Finding("outcome_field_forbidden", "protocol", f"禁止字段 {key}"))
    if not findings and route in payload:
        kind = "artifact" if route == "status" else ("verdict" if route == "verdict" else "")
        if kind:
            from harness.tools.mcp.submit.schemas import FIELD, SCHEMAS

            key = FIELD[kind]
            value = payload.get(key)
            matched = False
            for branch in SCHEMAS[kind]["oneOf"]:
                if branch["properties"][key].get("const") == value:
                    matched = True
                    for err in list(jsonschema.Draft202012Validator(branch).iter_errors(payload))[:10]:
                        pth = "/".join(map(str, err.absolute_path)) or key
                        findings.append(Finding("outcome_field_missing", "protocol", f"{pth}: {err.message}"))
                    break
            if not matched:
                allowed = [b["properties"][key]["const"] for b in SCHEMAS[kind]["oneOf"]]
                findings.append(
                    Finding("route_not_allowed", "protocol", f"{key} 必须是 {' | '.join(allowed)} 之一（收到 {value!r}）")
                )
    route_value = payload.get(route)
    outcome_meta = binding.outcomes.get(route_value) if route_value is not None else None
    if route_value is None:
        findings.append(Finding("outcome_field_missing", "protocol", f"{route} required"))
    elif outcome_meta is None:
        allowed = sorted(binding.outcomes.keys())
        findings.append(Finding("route_not_allowed", "protocol", f"{route} 必须是 {' | '.join(allowed)} 之一（收到 {route_value!r}）"))
    error_class: ErrorClass = "protocol" if findings else "none"
    root = str(ctx.get("artifacts_root") or "")
    if not findings and route_value == "done" and binding.route_field == "status":
        given = {_norm(a, root) for a in (payload.get("artifacts") or [])}
        for prod in ctx.get("produces") or []:
            rel = _norm(prod["path"], root)
            if rel not in given and not any(g == rel or g.startswith(rel + "/") for g in given):
                findings.append(Finding("artifacts_incomplete", "gate", f"artifacts 必须列出全部交付物：缺少 {rel}"))
        if check_files:
            for msg in _produce_errors(ctx.get("produces") or []):
                findings.append(Finding("produce_invalid", "gate", msg))
    if not findings and route_value == "redo_upstream" and binding.route_field == "status":
        targets: dict[str, list[str]] = ctx.get("redo_targets") or {}
        target = payload.get("target_node")
        if target not in targets:
            findings.append(
                Finding(
                    "redo_target_invalid",
                    "gate",
                    f"target_node {target!r} 不可回溯：只能是本次运行中位于当前节点之前且允许回溯的节点 "
                    f"({', '.join(targets) or '无'})",
                )
            )
        else:
            want = _REV.sub("", _norm(str(payload.get("artifact") or ""), root))
            art_raw = payload.get("artifact")
            if want not in targets[target]:
                findings.append(
                    Finding(
                        "redo_artifact_invalid",
                        "gate",
                        f"artifact {art_raw!r} 不是 {target} 的交付物 ({', '.join(targets[target])})",
                    )
                )
    if not findings and binding.route_field == "verdict":
        last = ctx.get("executor_last") or {}
        if not isinstance(last, dict):
            last = {}
        if route_value == "approve_redo_upstream" and last.get("status") != "redo_upstream":
            findings.append(Finding("redo_not_requested", "gate", "approve_redo_upstream 只能在执行者最近一次提交为 redo_upstream 时使用"))
        if route_value == "approve" and last.get("status") == "redo_upstream":
            findings.append(Finding("approve_while_redo_pending", "gate", "执行者请求回溯上游：只能 approve_redo_upstream / reject / terminate"))
    if findings and error_class == "none":
        error_class = "gate"
    return Decision(ok=not findings, error_class=error_class, findings=findings, outcome=route_value)