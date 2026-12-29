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
