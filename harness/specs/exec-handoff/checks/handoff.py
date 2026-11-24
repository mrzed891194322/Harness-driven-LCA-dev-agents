from spec_runtime.api import CheckContext, Finding


def note_well_formed(ctx: CheckContext) -> list[Finding]:
    submit = ctx.submit or {}
    handoff = submit.get("handoff")
    if handoff is None:
        return []
    if isinstance(handoff, str):
        if not handoff.strip():
            return [Finding("handoff_malformed", "block", "handoff 不能为空字符串")]
        return []
    return [Finding("handoff_malformed", "block", "handoff 必须是字符串")]