"""Logical tools and the existing, individually authorized MCP operations behind them."""

from __future__ import annotations

import re
from copy import deepcopy

# The grant names are stable in old snapshots. One control process continues to
# own the actor's revision, even when several groups operate on the same draft.
CONTROL = {
    "schema.read": "read",
    "schema.receipt": "read_receipt",
    "schema.inspect": "inspect_schema",
    "schema.edit": "edit",
    "schema.set_summary": "set_summary",
    "schema.declare_no_data": "declare_no_data",
    "schema.add_flows": "add_flows",
    "schema.add_observations": "add_observations",
    "schema.add_parameters": "add_parameters",
    "schema.add_missing": "add_missing",
    "schema.add_missing_observations": "add_missing_observations",
    "schema.add_missing_parameters": "add_missing_parameters",
    "schema.add_grouped_flows": "add_grouped_flows",
    "schema.add_grouped_subtotal": "add_grouped_subtotal",
    "schema.group_items": "group_items",
    "schema.adopt_calculated_flow": "adopt_calculated_flow",
    "schema.adopt_calculated_observation": "adopt_calculated_observation",
    "schema.adopt_calculated_parameter": "adopt_calculated_parameter",
    "schema.add_derived_flow": "add_derived_flow",
    "schema.add_derived_observation": "add_derived_observation",
    "schema.add_derived_parameter": "add_derived_parameter",
    "schema.correct_item": "correct_item",
    "schema.remove_item": "remove_item",
    "schema.validate": "validate",
    "mapping.record": "map_record",
    "mapping.candidates": "map_candidates",
    "mapping.select": "map_select",
    "mapping.defer": "map_defer",
    "mapping.summary": "map_summary",
    "openlca.build_model": "build_model",
    "workflow.help": "help",
    "workflow.review": "review",
    "workflow.send": "send",
    "workflow.pause": "pause",
    "workflow.deliver": "deliver",
    "workflow.shared_read": "shared_read",
    "workflow.shared_write": "shared_write",
    "workflow.check_next": "check_next",
}
NAMES = {v: k for k, v in CONTROL.items()}
GROUPS = {"schema", "workflow", "mapping", "openlca", "reader"}


def compile_groups(groups: dict) -> list[str]:
    """Read and PDF are separate grants on one source-bound reader."""
    grants = []
    for group, ops in groups.items():
        if (
            not isinstance(group, str)
            or not isinstance(ops, list)
            or not all(isinstance(op, str) and op and "." not in op for op in ops)
        ):
            raise ValueError("按工具组列出操作短名。")
        if group in ("harness_control", "control_openlca", "file_reader"):
            raise ValueError("请勿在同一岗位混用旧服务名和分组操作。")
        if group == "reader":
            if (
                set(ops) - {"read", "pdf"}
                or "read" not in ops
                or len(set(ops)) != len(ops)
            ):
                raise ValueError("reader 使用 [read]，允许 PDF 时用 [read, pdf]。")
            grants.append("read_source")
            if "pdf" in ops:
                grants.extend(
                    (
                        "file_reader.pdf_read",
                        "file_reader.pdf_search",
                        "file_reader.pdf_render",
                    )
                )
            continue
        for op in ops:
            key = f"{group}.{op}"
            if key in CONTROL:
                grants.append(CONTROL[key])
            elif group == "openlca":
                grants.append("control_openlca." + op)
            elif group in GROUPS:
                raise ValueError("未知操作 " + key)
            else:
                grants.append(key)
    return grants


def public_names(actions, tools, *, has_source):
    """Translate only granted physical tools. Register exactly one original reader."""
    names = {}
    for action in actions:
        if action in ("read_source", "read_receipt"):
            continue
        names["harness_control." + action] = NAMES[action]
    if "read_receipt" in actions:
        names["harness_control.read"] = "schema.read"
    if has_source:
        names["file_reader.read"] = "reader.read"
    for op in tools:
        if op.startswith("file_reader."):
            continue
        names[op] = (
            op.replace("control_openlca.", "openlca.", 1)
            if op.startswith("control_openlca.")
            else op
        )
    if len(set(names.values())) != len(names):
        raise ValueError("工具短名冲突。")
    return names


def routes(role, descriptors):
    controls = role["controls"]
    actions = [
        a
        for a in descriptors
        if a != "read" or {"read", "read_receipt"}.intersection(controls)
    ]
    fields = descriptors.get("read", {}).get("inputSchema", {}).get("properties", {})
    return public_names(
        actions,
        role["tools"],
        has_source="source" in fields and "read_source" in controls,
    )


def mcp(name):
    return "mcp__" + name.replace(".", "__")


def registered(role, descriptors):
    return {mcp(p): mcp(n) for p, n in routes(role, descriptors).items()}


def hint(text):
    """Translate terse help only. Never rewrite a source, a draft or an ID."""
    return re.sub(
        r"(?<![\w.])(?:map_(?:record|select|candidates|defer|summary)|inspect_schema|build_model|(?:edit|read|send|shared_write|shared_read|deliver|pause|review|check_next)(?=\())(?!\w)",
        lambda match: NAMES[match[0]],
        text,
        flags=re.ASCII,
    )


def offered_controls(role, tools):
    """One MCP surface. Keep the full argument validator behind the compact descriptions."""
    allowed = routes(role, tools)
    offered = {
        k: deepcopy(v) for k, v in tools.items() if "harness_control." + k in allowed
    }
    if "read" in offered:
        read = offered["read"]
        props = read["inputSchema"]["properties"]
        props.pop("source", None)
        read["description"] = (
            "空参数读当前主稿，用 index 或 item_ids 定位。编辑或复核前先读稿，写入失败以主稿为准。"
            if "revision" in props else ""
        )
        if "calculation_id" in props:
            read["description"] += "按编号单独读回执。"
    for tool in offered.values():
        tool["description"] = hint(tool["description"])

        # Original identifiers already appear in the source list. Avoid repeating
        # the complete catalog for every observation, process and reference.
        def shorten(rule):
            if not isinstance(rule, dict):
                return
            fields = rule.get("properties", {})
            if "enum" in fields.get("source", {}):
                fields["source"] = {
                    "type": "string",
                    "description": "原件编号，如 S1。",
                }
            for field in fields.values():
                shorten(field)
            if "items" in rule:
                shorten(rule["items"])

        shorten(tool["inputSchema"])
    return offered


def feedback(name, result):
    """Keep navigation short. Do not edit source payloads or permission refusals."""
    from .pages import fits

    if result.get("code") == "permission_denied":
        return result
    reply = dict(result)
    for key in ("next", "tips", "error"):
        if isinstance(reply.get(key), str):
            reply[key] = hint(reply[key])
    problems = reply.get("errors")
    if problems and isinstance(problems, list):
        issue = problems[0]
        if isinstance(issue, dict):
            location = issue.get("path") or issue.get("id") or ""
            reason = issue.get("message") or issue.get("error")
            if reason:
                reply.setdefault("tips", hint(f"{location} {reason}".strip())[:160])
        if len(problems) > 3:
            reply.setdefault("error_count", len(problems))
            reply["errors"] = problems[:3]
    if (
        not reply.get("ok")
        and reply.get("code") == "invalid_arguments"
        and not reply.get("tips")
        and "参数不符合工具定义" in reply.get("error", "")
    ):
        reply["tips"] = f"核对 {NAMES.get(name, name)} 的必填字段和类型。"
    return reply if fits(reply) else result
