"""Submit validation: P5 evaluate path + legacy replay compat + MCP flat schema (HEAD 50662373)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from harness.tools.shared.spec_runtime.submit_evaluate import evaluate
from harness.tools.shared.spec_runtime.submit_tool import decision_to_errors, document_to_binding

_STR = {"type": "string"}
EXECUTOR_SCHEMA: dict[str, Any] = {"oneOf": [
    {"type": "object", "properties": {"status": {"const": "done"}, "summary": {"type": "string", "minLength": 1},
                                      "artifacts": {"type": "array", "minItems": 1, "items": _STR}},
     "required": ["status", "summary", "artifacts"], "additionalProperties": False},
    {"type": "object", "properties": {"status": {"const": "blocked"}, "reason": {"type": "string", "minLength": 20}},
     "required": ["status", "reason"], "additionalProperties": False},
    {"type": "object", "properties": {"status": {"const": "redo_upstream"}, "target_node": _STR, "artifact": _STR,
                                      "field": _STR, "evidence": {"type": "string", "minLength": 20},
                                      "requested_change": {"type": "string", "minLength": 10}},
     "required": ["status", "target_node", "artifact", "field", "evidence", "requested_change"],
     "additionalProperties": False},
    {"type": "object", "properties": {"status": {"const": "assign_executor"}, "summary": _STR},
     "required": ["status"], "additionalProperties": False},
    {"type": "object", "properties": {"status": {"const": "assign_reviewer"}, "summary": _STR},
     "required": ["status"], "additionalProperties": False},
]}
_ISSUE = {"type": "object", "required": ["where", "problem", "expected"],
          "properties": {"where": _STR, "problem": _STR, "expected": _STR}}
REVIEWER_SCHEMA: dict[str, Any] = {"oneOf": [
    {"type": "object", "properties": {"verdict": {"const": "approve"}, "summary": _STR, "comment": _STR},
     "required": ["verdict"], "additionalProperties": False},
    {"type": "object", "properties": {"verdict": {"const": "reject"}, "comment": _STR,
                                      "issues": {"type": "array", "minItems": 1, "items": _ISSUE}},
     "required": ["verdict", "issues"], "additionalProperties": False},
    {"type": "object", "properties": {"verdict": {"const": "approve_redo_upstream"}, "comment": _STR},
     "required": ["verdict"], "additionalProperties": False},
    {"type": "object", "properties": {"verdict": {"const": "terminate"}, "comment": _STR,
                                      "reason": {"type": "string", "minLength": 20}},
     "required": ["verdict", "reason"], "additionalProperties": False},
]}
SCHEMAS = {"artifact": EXECUTOR_SCHEMA, "verdict": REVIEWER_SCHEMA}
FIELD = {"artifact": "status", "verdict": "verdict"}
_REV = re.compile(r"\.rev\d+(?=\.|/|$)")
_ARRAY_FIELDS = ("artifacts", "issues")

_ALL_ARTIFACT = ["done", "blocked", "redo_upstream", "assign_executor", "assign_reviewer"]
_ALL_VERDICT = ["approve", "reject", "approve_redo_upstream", "terminate"]

_NULL_STR = {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None}
_NULL_STR_LIST = {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}], "default": None}
_NULL_ISSUES = {"anyOf": [{"type": "array", "items": _ISSUE}, {"type": "null"}], "default": None}


def mcp_flat_input_schema(kind: Literal["artifact", "verdict"], route_enum: list[str] | None = None) -> dict[str, Any]:
    """HEAD ``50662373`` list_tools shape: flat properties, only route enum may narrow."""
    if kind == "verdict":
        enum = sorted(route_enum or _ALL_VERDICT)
        return {
            "type": "object",
            "title": "submitArguments",
            "required": ["verdict"],
            "properties": {
                "verdict": {"type": "string", "title": "Verdict", "enum": enum},
                "summary": {**_NULL_STR, "title": "Summary"},
                "issues": {**_NULL_ISSUES, "title": "Issues"},
                "comment": {**_NULL_STR, "title": "Comment"},
                "reason": {**_NULL_STR, "title": "Reason"},
            },
        }
    enum = sorted(route_enum or _ALL_ARTIFACT)
    return {
        "type": "object",
        "title": "submitArguments",
        "required": ["status"],
        "properties": {
            "artifact": {**_NULL_STR, "title": "Artifact"},
            "artifacts": {**_NULL_STR_LIST, "title": "Artifacts"},
            "evidence": {**_NULL_STR, "title": "Evidence"},
            "field": {**_NULL_STR, "title": "Field"},
            "reason": {**_NULL_STR, "title": "Reason"},
            "requested_change": {**_NULL_STR, "title": "Requested Change"},
            "status": {"type": "string", "title": "Status", "enum": enum},
            "summary": {**_NULL_STR, "title": "Summary"},
            "target_node": {**_NULL_STR, "title": "Target Node"},
        },
    }


def _schema_errors(kind: str, payload: dict) -> list[str]:
    import jsonschema

    key = FIELD[kind]
    value = payload.get(key)
    for branch in SCHEMAS[kind]["oneOf"]:
        if branch["properties"][key]["const"] == value:
            errs = list(jsonschema.Draft202012Validator(branch).iter_errors(payload))
            return [f"{'/'.join(map(str, e.absolute_path)) or key}: {e.message}" for e in errs[:10]]
    allowed = [b["properties"][key]["const"] for b in SCHEMAS[kind]["oneOf"]]
    return [f"{key} 必须是 {' | '.join(allowed)} 之一（收到 {value!r}）"]


def produce_errors(produces: list[dict]) -> list[str]:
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
                import jsonschema

                for err in list(jsonschema.Draft202012Validator(schema).iter_errors(data))[:10]:
                    loc = "/".join(str(p) for p in err.absolute_path) or "(根)"
                    errors.append(f"{path.name} {loc}: {err.message}")
        elif not path.is_dir() or not any(path.rglob("*")):
            errors.append(f"缺少交付目录或为空：{path}")
    return errors


def _norm(entry: str, root: str) -> str:
    p = entry.strip()
    if root and p.startswith(root.rstrip("/") + "/"):
        p = p[len(root.rstrip("/")) + 1:]
    for pre in ("./", "workspace/artifacts/", "artifacts/", "workspace/runs/_run/artifacts/", "runs/_run/artifacts/"):
        if p.startswith(pre):
            p = p[len(pre):]
    return p.strip("/")


def coerce_stringified_arrays(payload: dict) -> dict:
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


def validate_compat(
    payload: dict,
    context: dict | None,
    *,
    binding_doc: dict | None = None,
    check_files: bool = True,
) -> list[str]:
    ctx = context or {}
    if binding_doc is None and ctx.get("protocol") == 3:
        return []
    if binding_doc is None:
        return []
    from harness.tools.shared.spec_runtime.submit_tool import repo_root_from_env

    root = repo_root_from_env()
    binding = document_to_binding(root, binding_doc)
    dec = evaluate(binding, payload, ctx, check_files=check_files)
    return decision_to_errors(dec)


def validate(kind: str, payload: dict, context: dict | None = None, *, check_files: bool = True) -> list[str]:
    """Legacy signature; delegates to evaluate when protocol 3 work_context is present."""
    ctx = context or {}
    payload = coerce_stringified_arrays(payload)
    if ctx.get("protocol") == 3 and ctx.get("binding_hash"):
        binding_doc = ctx.get("_binding_doc")
        if binding_doc:
            return validate_compat(payload, ctx, binding_doc=binding_doc, check_files=check_files)
        from harness.tools.shared.spec_runtime.submit_tool import repo_root_from_env, document_to_binding

        spec_path = (ctx.get("spec") or {}).get("path") if isinstance(ctx.get("spec"), dict) else None
        if not spec_path:
            edges = ctx.get("routes") or []
            whens = [r.get("when") for r in edges if isinstance(r, dict)]
            if whens:
                binding_doc = {
                    "protocol": 3,
                    "spec": {"path": spec_path or ctx.get("spec_id", "")},
                    "route_field": "status" if kind == "artifact" else "verdict",
                    "outcomes": {w: {} for w in whens if w},
                    "tool": {"input_schema": {}},
                    "binding_hash": ctx.get("binding_hash"),
                }
        if binding_doc:
            root = repo_root_from_env()
            binding = document_to_binding(root, binding_doc)
            dec = evaluate(binding, payload, ctx, check_files=check_files)
            return decision_to_errors(dec)

    errors = _schema_errors(kind, payload)
    if errors:
        return errors
    root = str(ctx.get("artifacts_root") or "")
    if kind == "artifact":
        status = payload["status"]
        if status == "done":
            given = {_norm(a, root) for a in payload["artifacts"]}
            for prod in ctx.get("produces") or []:
                rel = _norm(prod["path"], root)
                if rel not in given and not any(g == rel or g.startswith(rel + "/") for g in given):
                    errors.append(f"artifacts 必须列出全部交付物：缺少 {rel}")
            if check_files:
                errors += produce_errors(ctx.get("produces") or [])
        elif status == "redo_upstream":
            targets: dict[str, list[str]] = ctx.get("redo_targets") or {}
            target = payload["target_node"]
            if target not in targets:
                errors.append(
                    f"target_node {target!r} 不可回溯：只能是本次运行中位于当前节点之前且允许回溯的节点 "
                    f"({', '.join(targets) or '无'})"
                )
            else:
                want = _REV.sub("", _norm(payload["artifact"], root))
                if want not in targets[target]:
                    errors.append(
                        f"artifact {payload['artifact']!r} 不是 {target} 的交付物 ({', '.join(targets[target])})"
                    )
    else:
        last = ctx.get("executor_last") or {}
        if not isinstance(last, dict):
            last = {}
        if payload["verdict"] == "approve_redo_upstream" and last.get("status") != "redo_upstream":
            errors.append("approve_redo_upstream 只能在执行者最近一次提交为 redo_upstream 时使用")
        if payload["verdict"] == "approve" and last.get("status") == "redo_upstream":
            errors.append("执行者请求回溯上游：只能 approve_redo_upstream / reject / terminate")
    return errors