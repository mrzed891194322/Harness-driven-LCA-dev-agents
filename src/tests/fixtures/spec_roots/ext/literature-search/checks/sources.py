from __future__ import annotations

from harness.tools.shared.spec_runtime.api import CheckContext, Finding


def check(ctx: CheckContext) -> list[Finding]:
    sub = ctx.submit or {}
    if sub.get("status") != "report":
        return []
    if not str(sub.get("summary") or "").strip():
        return [Finding("summary_missing", "gate", "report 需要 summary")]
    return []