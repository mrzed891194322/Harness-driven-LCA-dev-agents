"""Frozen HEAD 50662373 submit contract for offline, in-memory audit."""
from __future__ import annotations

import re
from typing import Any

LEGACY_SUBMIT_TOOL_ID = "mcp__submit__submit"
PRIOR_WORK_SERVER = "harness_work"
PRIOR_WORK_SUBMIT_TOOL_ID = "mcp__harness_work__submit"
LEGACY_WORK_SERVER_ENV = "HARNESS_WORK_SERVER"
HISTORICAL_SUBMIT_TOOL_IDS: frozenset[str] = frozenset({LEGACY_SUBMIT_TOOL_ID, PRIOR_WORK_SUBMIT_TOOL_ID})
LEGACY_SUBMIT_KIND_ENV = "WORKFLOW_SUBMIT_KIND"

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


def _norm(entry: str, root: str) -> str:
    p = entry.strip()
    if root and p.startswith(root.rstrip("/") + "/"):
        p = p[len(root.rstrip("/")) + 1:]
    for pre in ("./", "workspace/artifacts/", "artifacts/", "workspace/runs/_run/artifacts/", "runs/_run/artifacts/"):
        if p.startswith(pre):
            p = p[len(pre):]
    return p.strip("/")


def validate_frozen_head_submit(kind: str, payload: dict, context: dict | None = None) -> list[str]:
    """Check historical argument shape, declared paths and redo interlocks."""
    ctx = context or {}
    if ctx.get("protocol") == 3:
        return ["protocol 3 requires a protected host binding"]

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