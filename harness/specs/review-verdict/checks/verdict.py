from spec_runtime.api import CheckContext, Finding, ReviewView


def approve_preconditions(ctx: CheckContext) -> list[Finding]:
    if ctx.pending_redo is not None:
        return [Finding("approve_while_redo_pending", "block", "有待处理的回溯请求时不允许 approve")]
    review = ctx.review or ReviewView()
    if review.mode != "review":
        return [Finding("review_mode_invalid", "block", "审查未处于 review 模式")]
    gate = ctx.node_gate(purpose="review_approve")
    if gate.block_count:
        if gate.items:
            return list(gate.items)
        return [
            Finding("review_approve_blocked", "block", f"审查批准门禁未通过（{gate.block_count} 项）")
        ]
    target_digest = review.target_digest
    if not isinstance(target_digest, str) or not target_digest.strip():
        return [Finding("review_digest_missing", "block", "审查目标摘要未设置")]
    if target_digest != ctx.outputs_digest:
        return [Finding("review_digest_mismatch", "block", "审查目标摘要与当前产物不一致")]
    return []


def redo_precondition(ctx: CheckContext) -> list[Finding]:
    if ctx.pending_redo is None:
        return [Finding("redo_not_requested", "block", "未收到可批准的回溯请求")]
    return []


def issues_well_formed(ctx: CheckContext) -> list[Finding]:
    submit = ctx.submit or {}
    issues = submit.get("issues")
    if issues is None:
        return [Finding("outcome_field_missing", "block", "reject 需要 issues")]
    if not isinstance(issues, list) or not issues:
        return [Finding("outcome_field_missing", "block", "issues 必须为非空数组")]
    findings: list[Finding] = []
    for i, item in enumerate(issues):
        if not isinstance(item, dict):
            findings.append(Finding("issues_malformed", "block", f"issues[{i}] 必须是对象"))
            continue
        for key in ("where", "problem", "expected"):
            val = item.get(key)
            if not isinstance(val, str) or not val.strip():
                findings.append(Finding("issues_malformed", "block", f"issues[{i}].{key} 必填且为非空字符串"))
    return findings