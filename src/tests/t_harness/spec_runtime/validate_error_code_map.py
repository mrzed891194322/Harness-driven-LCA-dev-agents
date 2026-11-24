"""Map HEAD ``schemas.validate()`` messages to §3.6.3 finding codes (§5.6).

Authority: ``harness/tools/mcp/submit/schemas.py`` — same strings live ``validate()`` emits
today; evaluate must stay accept/reject-aligned without replacing validate().

**Limitation (HEAD 50662373):** ``validate()`` has no ``outcome_field_forbidden``; forbidden
fields on a submit branch surface as jsonschema ``additionalProperties`` errors and map to
``outcome_field_missing``. Only ``evaluate()`` with explicit binding ``forbidden`` emits
``outcome_field_forbidden`` (see ``test_outcome_field_forbidden.py``).
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness.tools.shared.spec_runtime.api import Finding

# (code, pattern) — first match wins; patterns are anchored on full message unless noted.
_VALIDATE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("approve_while_redo_pending", re.compile(r"^执行者请求回溯上游")),
    ("redo_not_requested", re.compile(r"^approve_redo_upstream 只能在")),
    ("artifacts_incomplete", re.compile(r"^artifacts 必须列出全部交付物")),
    ("redo_target_invalid", re.compile(r"^target_node .+ 不可回溯")),
    ("redo_artifact_invalid", re.compile(r"^artifact .+ 不是 .+ 的交付物")),
    ("outcome_field_forbidden", re.compile(r"^禁止字段 ")),
    ("outcome_field_missing", re.compile(r"^缺少必填字段 ")),
    ("route_not_allowed", re.compile(r"^(status|verdict) 必须是 .+ 之一")),
    ("produce_invalid", re.compile(r"^(缺少交付物或为空|缺少交付目录或为空|.+ 不是合法 JSON)")),
    ("produce_invalid", re.compile(r"^.+\.json .+: ")),
    ("outcome_field_missing", re.compile(r"^.+: ")),
)


def codes_from_validate_messages(messages: list[str]) -> set[str]:
    codes: set[str] = set()
    for msg in messages:
        matched = False
        for code, pat in _VALIDATE_RULES:
            if pat.search(msg):
                codes.add(code)
                matched = True
                break
        if not matched and msg.strip():
            raise AssertionError(f"unmapped validate() message: {msg!r}")
    return codes


def codes_from_findings(findings: list[Finding]) -> set[str]:
    return {f.code for f in findings}