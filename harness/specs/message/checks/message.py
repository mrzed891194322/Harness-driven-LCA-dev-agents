"""Message well-formedness beyond the JSON schema (harness-arch-v6 §5.2–§5.3, §6.3).

``ctx`` keys: ``sender`` / ``sender_kind`` / ``orchestrator`` / ``agents`` ({id: kind}) / ``for_spec`` /
``receiver_writes`` ({agent: [workspace-relative paths]}) / ``intents`` (from the message spec).
"""
from pathlib import PurePosixPath

from spec_runtime.api import Finding

MIN_REASON_LEN = 20


def _inside(path: str, allowed: str) -> bool:
    p, a = PurePosixPath(path), PurePosixPath(allowed)
    return p == a or a in p.parents


def well_formed(payload, ctx):
    out = []
    sender, kind = ctx["sender"], ctx["sender_kind"]
    agents, orch = ctx["agents"], ctx["orchestrator"]
    to, intent = payload.get("to"), payload.get("intent")
    meta = ctx["intents"].get(intent)
    if meta is None:
        return [Finding("intent_invalid", "block", f"未知 intent：{intent!r}")]
    if kind not in meta["from"]:
        out.append(Finding("intent_role_mismatch", "block", f"{kind} 不能发送 intent={intent}"))
    for key in meta.get("requires") or []:
        if payload.get(key) in (None, "", {}):
            out.append(Finding("message_field_missing", "block", f"intent={intent} 需要 {key}"))
    if kind == "orchestrator":
        if to not in agents or to == orch:
            out.append(Finding("to_invalid", "block", f"to 必须是本节点子 agent：{sorted(a for a in agents if a != orch)}"))
    elif to != orch:
        out.append(Finding("to_invalid", "block", f"子 agent 只能发给编排者 {orch!r}"))
    if to == sender:
        out.append(Finding("to_invalid", "block", "不能发给自己"))
    if payload.get("for_spec") != ctx["for_spec"]:
        out.append(Finding("for_spec_invalid", "block", f"for_spec 必须是 {ctx['for_spec']!r}"))
    for i, item in enumerate(payload.get("files") or []):
        path = PurePosixPath(str(item.get("path", "")))
        if path.is_absolute() or ".." in path.parts or not path.parts:
            out.append(Finding("file_invalid", "block", f"files[{i}].path 必须是 workspace 内相对路径"))
            continue
        if item.get("mode") == "rw":
            allowed = (ctx["receiver_writes"] or {}).get(to) or []
            if not any(_inside(path.as_posix(), a) for a in allowed):
                out.append(Finding("rw_outside_writes", "block",
                                   f"files[{i}] rw 只能是接收方 {to!r} 已声明的写路径：{allowed}"))
    if intent == "blocked" and len(str(payload.get("reason") or "").strip()) < MIN_REASON_LEN:
        out.append(Finding("reason_too_short", "block", f"blocked 的 reason 至少 {MIN_REASON_LEN} 字"))
    verdict = payload.get("verdict")
    if verdict is not None and intent != "review":
        out.append(Finding("verdict_unexpected", "block", "只有 intent=review 可带 verdict"))
    if intent == "review" and isinstance(verdict, dict):
        if verdict.get("decision") == "rework":
            target = verdict.get("target")
            if agents.get(target) != "worker":
                out.append(Finding("rework_target_invalid", "block",
                                   f"rework.target 必须是本节点 worker：{sorted(a for a, k in agents.items() if k == 'worker')}"))
            issues = verdict.get("issues")
            if not isinstance(issues, list) or not issues:
                out.append(Finding("issues_missing", "block", "rework 需要非空 issues"))
            else:
                for j, issue in enumerate(issues):
                    for key in ("where", "problem", "expected"):
                        if not str((issue or {}).get(key) or "").strip():
                            out.append(Finding("issues_malformed", "block", f"issues[{j}].{key} 必填且非空"))
        elif verdict.get("decision") == "allow_submit" and (verdict.get("target") or verdict.get("issues")):
            out.append(Finding("verdict_extra", "block", "allow_submit 不带 target / issues"))
    return out
