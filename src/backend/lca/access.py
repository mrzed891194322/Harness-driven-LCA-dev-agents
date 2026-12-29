"""Describe existing grants. Hints never register tools or choose the next agent."""

from __future__ import annotations


def normalize(operation: str) -> str:
    if operation.startswith("mcp__") and operation.count("__") == 2:
        operation = operation[5:].replace("__", ".")
    return operation.removeprefix("harness_control.")


def _grants(spec, actor):
    from .control import descriptors

    return set(descriptors(spec, actor)) | set(spec["agents"][actor].get("tools", []))


def _contacts(spec, actor):
    return {
        name: _grants(spec, name)
        for name in spec["agents"][actor].get("contacts", [])
        if name in spec["agents"] and name != actor
    }


def _answer(actor, op, allowed, contacts):
    recipients = [name for name, actions in contacts.items() if op in actions]
    result = dict(operation=op, actor=actor, allowed=allowed, contacts=recipients)
    if not allowed:
        hint = (
            "请让有权限的联系人 "
            + "、".join(recipients)
            + " 处理。可用 send(to,message) 说明任务，附已有的行号或回执编号。"
            if recipients
            else "没有可直接联系且获此授权的角色。请核对操作名，或说明缺口并请求协助。"
        )
        return {
            **result,
            "code": "permission_denied",
            "error": "当前角色无权限。" + hint,
        }
    return result


def check(spec, actor, operation):
    op = normalize(operation)
    return _answer(actor, op, op in _grants(spec, actor), _contacts(spec, actor))


def denial_catalog(spec, actor) -> dict[str, str]:
    """Only pass the actionable, per-contact denials to the Pi execution guard."""
    own = _grants(spec, actor)
    contacts = _contacts(spec, actor)
    catalog = {}
    for op in set().union(*contacts.values()) - own:
        tool = op if "." in op else "harness_control." + op
        catalog["mcp__" + tool.replace(".", "__")] = _answer(
            actor, op, False, contacts
        )["error"]
    return catalog


def permission_hint(spec, actor) -> str:
    contacts = _contacts(spec, actor)
    own = _grants(spec, actor)
    lines = []
    for name, grants in contacts.items():
        extra = sorted(grants - own)
        if extra:
            lines.append(name + " 可协助 " + "、".join(extra))
    return (
        "可用 check_access(operation) 核对权限。无权限时可携证据联系同事，不得伪造回执。"
        + "。".join(lines)
    )


def query(spec, actor, operation: str) -> dict:
    """Interpret harmless spelling variants for *discovery only*, never dispatch."""
    import re
    from difflib import get_close_matches

    granted, contacts = _grants(spec, actor), _contacts(spec, actor)
    visible = granted.union(*contacts.values())
    raw = operation.strip()
    signature = re.fullmatch(r"([\w.]+)\([^()]*\)", raw)
    op = normalize(signature[1] if signature else raw)
    if op not in visible and op.replace(".", "_") in visible:
        op = op.replace(".", "_")
    if op not in visible and "." not in op:
        options = sorted(n for n in visible if n.endswith("." + op))
        if len(options) == 1:
            op = options[0]
    if op in visible:
        result = _answer(actor, op, op in granted, contacts)
        if raw != op:
            result["resolved_as"] = op
        if signature and op == "read":
            result["scope"] = (
                "仅表示可调用 read。资料须另核对绑定范围，回执须属于本次运行。"
            )
        return result
    # Known operations with no direct delegate still get an honest denial.
    if any(
        op in _grants(spec, name)
        for name in spec["agents"]
        if name not in contacts and name != actor
    ):
        return _answer(actor, op, False, {})
    if op in contacts:
        return dict(
            operation=op,
            actor=actor,
            allowed=False,
            code="contact_name",
            contacts=[],
            operations=sorted(contacts[op] - granted),
            error=f"{op} 是联系人。可用 send 传递问题，或按具体操作名核对权限。",
        )
    suggestions = get_close_matches(op, sorted(visible), n=4, cutoff=0.6)
    return dict(
        operation=op,
        actor=actor,
        allowed=False,
        code="unknown_operation",
        contacts=[],
        suggestions=suggestions,
        error="未识别该操作。请核对工具名及可用操作，不要据此转交或判断资料权限。",
    )
