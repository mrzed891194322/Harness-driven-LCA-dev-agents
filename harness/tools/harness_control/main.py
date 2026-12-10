"""Host-bound system tool server ``harness_control`` (harness-arch-v6 D20, §5, §6, §10.3).

Exposes ``send`` (every agent), ``deliver`` + ``node_status`` (orchestrator only) and the writer helpers
``spec_inspect`` / ``spec_validate`` / ``spec_scaffold`` / ``spec_render``. Each call re-reads the host-owned
turn context. An accepted ``send`` / ``deliver`` publishes one envelope to ``WORKFLOW_SUBMIT_FILE``, which
ends the turn (pi-runtime settle guard).
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

import jsonschema
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from backend.workflow.node_exits import DELIVER_SCHEMA, deliver_errors
from harness.tools.harness_control.control import (
    accepted_record,
    load_context,
    repo_root_from_env,
    tool_descriptors,
    tools_hash,
)
from harness.tools.harness_control.pathguard import PathGuard
from harness.tools.harness_control.tools.inspect import inspect
from harness.tools.harness_control.tools.render import render
from harness.tools.harness_control.tools.scaffold import scaffold
from harness.tools.harness_control.tools.validate import validate
from harness.tools.shared.spec_runtime.package import load_message_package
from harness.tools.shared.spec_runtime.product import load_check


class Work:
    def __init__(self):
        self.env = os.environ
        self.root = repo_root_from_env()
        self.context_path = Path(self.env["WORKFLOW_CONTROL_CONTEXT"])
        self.context = load_context(self.context_path)
        self.message = load_message_package(self.root)
        self.visible = list(self.context["visible_tools"])
        self.descriptors = tool_descriptors(self.message.schema, self.visible)
        if tools_hash(self.descriptors) != self.context["tools_hash"]:
            raise ValueError("binding_drift")
        self.guard = PathGuard(self.env, self.context["rev"])


def _reject(env, ctx, tool, findings):
    errors = [f["msg"] for f in findings if f.get("severity") != "warn"]
    row = {"agent": (ctx or {}).get("agent"), "tool": tool, "codes": [f["code"] for f in findings],
           "errors": errors[:20]}
    if log_path := env.get("WORKFLOW_REJECTIONS_FILE", "").strip():
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": False, "accepted": False, "errors": errors[:20], "findings": findings}


def _publish_once(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, path)
            except FileExistsError:
                return False
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return True


def _finding(code, msg):
    return {"code": code, "severity": "block", "msg": msg}


def message_findings(work, payload):
    """Schema + ``checks/message.py`` + listed ``ro`` files must exist; existing listed files must be readable to the sender."""
    ctx = work.context
    payload = dict(payload)
    payload.setdefault("for_spec", ctx["for_spec"])
    out = [_finding("schema", f"{'/'.join(map(str, e.absolute_path)) or '(根)'}: {e.message}")
           for e in jsonschema.Draft202012Validator(work.message.schema).iter_errors(payload)]
    if out:
        return payload, out
    check_ctx = {"sender": ctx["agent"], "sender_kind": ctx["kind"], "orchestrator": ctx["orchestrator"],
                 "agents": ctx["agents"], "for_spec": ctx["for_spec"], "receiver_writes": ctx["receiver_writes"],
                 "intents": work.message.intents}
    for item in work.message.checks:
        fn = load_check(work.root / work.message.path, item["entry"])
        out.extend(asdict(f) for f in fn(payload, check_ctx) or [])
    workspace = Path(ctx["workspace"])
    for i, item in enumerate(payload.get("files") or []):
        target = workspace / item["path"]
        if ".." in Path(item["path"]).parts:
            continue  # reported by the check
        if not target.exists():
            if item.get("mode") == "rw":
                continue  # a write assignment may name a file the receiver is yet to create
            out.append(_finding("file_missing", f"files[{i}] 不存在：{item['path']}"))
        elif not work.guard.can_read(target.relative_to(work.guard.repo) if target.is_relative_to(work.guard.repo) else target):
            out.append(_finding("file_unreadable", f"files[{i}] 你自己读不到，不能转交：{item['path']}"))
    return payload, out


def _accept(work, tool, body):
    ctx = work.context
    target = Path(work.env["WORKFLOW_SUBMIT_FILE"])
    record = accepted_record(work.context_path, ctx["round"])
    if record.is_file():
        _publish_once(target, record.read_bytes())  # finish an interrupted first publish
        return {"ok": True, "accepted": False, "already_submitted": True}
    if target.exists():
        return _reject(work.env, ctx, tool, [_finding("unverified_submit", "submit has no acceptance record")])
    envelope = {"tool": tool, "from": ctx["agent"], "round": ctx["round"], "node": ctx["node_id"],
                "workflow": ctx["workflow"], "sent_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "tools_hash": ctx["tools_hash"], **body}
    data = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
    first = _publish_once(record, data)
    _publish_once(target, data if first else record.read_bytes())
    return {"ok": True, "accepted": first, **({} if first else {"already_submitted": True})}


def send(args):
    try:
        work = Work()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return _reject(os.environ, None, "send", [_finding("binding_invalid", str(exc))])
    if "send" not in work.visible:
        return _reject(work.env, work.context, "send", [_finding("tool_hidden", "send is not available")])
    payload, findings = message_findings(work, args)
    if any(f.get("severity") != "warn" for f in findings):
        return _reject(work.env, work.context, "send", findings)
    return _accept(work, "send", {"message": payload})


def deliver(args):
    try:
        work = Work()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return _reject(os.environ, None, "deliver", [_finding("binding_invalid", str(exc))])
    if "deliver" not in work.visible:
        return _reject(work.env, work.context, "deliver", [_finding("tool_hidden", "只有编排者可以 deliver")])
    errors = [e.message for e in jsonschema.Draft202012Validator(DELIVER_SCHEMA).iter_errors(args)]
    status = work.context.get("node_status") or {}
    errors += deliver_errors(dict(args), redo_targets=list(work.context.get("redo_targets") or []),
                             redos_left=int((status.get("budget") or {}).get("max_redos", {}).get("left", 0)))
    if errors:
        return _reject(work.env, work.context, "deliver", [_finding("deliver_invalid", e) for e in errors])
    return _accept(work, "deliver", {"deliver": dict(args)})


def node_status(_args):
    work = Work()
    if "node_status" not in work.visible:
        raise PermissionError("node_status")
    return work.context.get("node_status") or {}


_SUBJECT = {"enum": ["bound", "node_produces"]}
_SLOT = {"type": "string"}
_HELPERS = {
    "spec_inspect": (inspect, "Inspect this node's product spec and its resolved slots.", {"subject": _SUBJECT}, []),
    "spec_validate": (validate, "Run the product spec checks on the current slot files (read-only).", {}, []),
    "spec_scaffold": (scaffold, "Create a declared skeleton at its slot path.", {"slot": _SLOT}, ["slot"]),
    "spec_render": (render, "Render a declared derived slot.", {"slot": _SLOT}, ["slot"]),
}


def _call(name, schema, args):
    work = Work()
    if name not in work.visible:
        raise PermissionError(name)
    jsonschema.validate(args, schema)
    return _HELPERS[name][0](work, **args)


def create_server():
    import mcp.types as types

    work = Work()
    server = Server("harness_control")
    handlers = {"send": send, "deliver": deliver, "node_status": node_status}
    descriptors = list(work.descriptors)
    for name, (_, desc, properties, required) in _HELPERS.items():
        if name in work.visible:
            schema = {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
            descriptors.append({"name": name, "description": desc, "inputSchema": schema})
            handlers[name] = partial(_call, name, schema)
    visible = {d["name"] for d in descriptors}

    async def _list_tools(_req, _params):
        return types.ListToolsResult(tools=[types.Tool(**d) for d in descriptors])

    async def _call_tool(_req, params: types.CallToolRequestParams):
        if params.name not in visible:
            raise ValueError(f"unknown tool {params.name!r}")
        raw = params.arguments if isinstance(params.arguments, dict) else {}
        result = handlers[params.name](dict(raw))
        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])

    server.add_request_handler("tools/list", types.PaginatedRequestParams, _list_tools)
    server.add_request_handler("tools/call", types.CallToolRequestParams, _call_tool)
    return server


async def main():
    server = create_server()
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
