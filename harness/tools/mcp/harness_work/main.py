"""Host-bound MCP work tools. Each call reads the current turn's protected context."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from functools import partial
import json
import os
from pathlib import Path
import tempfile
import time

import jsonschema
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from harness.tools.mcp.harness_work.pathguard import PathGuard
from harness.tools.mcp.harness_work.tools.inspect import inspect
from harness.tools.mcp.harness_work.tools.render import render
from harness.tools.mcp.harness_work.tools.scaffold import scaffold
from harness.tools.mcp.harness_work.tools.validate import decision, validate
from harness.tools.shared.spec_runtime.submit_evaluate import normalize_submit_payload
from harness.tools.shared.spec_runtime.submit_tool import (
    accepted_record, document_to_binding, load_binding_document, register_submit, repo_root_from_env,
)


class Work:
    def __init__(self):
        self.env = os.environ
        self.root = repo_root_from_env()
        doc = load_binding_document(self.env["WORKFLOW_SPEC_BINDING_FILE"])
        self.binding = document_to_binding(self.root, doc)
        self.context = load_binding_document(self.env["WORKFLOW_WORK_CONTEXT"])
        if (self.context["protocol"] != 3 or self.context["binding_hash"] != self.binding.binding_hash
                or self.context["agent"] != doc["agent"] or self.context["node_id"] != doc["node_id"]):
            raise ValueError("binding_drift")
        self.visible = self.context["visible_work_tools"]
        self.guard = PathGuard(self.env, self.context["node_rev"])


def _reject(env, agent, spec_id, outcome, findings):
    errors = [f["msg"] for f in findings if f["severity"] != "warn"]
    row = {"agent": agent, "spec_id": spec_id, "outcome": outcome,
           "codes": [f["code"] for f in findings], "errors": errors[:20]}
    if log_path := env.get("WORKFLOW_REJECTIONS_FILE", "").strip():
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": False, "accepted": False, "errors": errors[:20], "findings": findings}


def _publish_once(path, data):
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


def submit(args):
    try:
        work = Work()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return _reject(os.environ, None, None, None, [{"code": "binding_invalid", "severity": "block", "msg": str(exc)}])
    target = Path(work.env["WORKFLOW_SUBMIT_FILE"])
    already = {"ok": True, "accepted": False, "already_submitted": True}
    record = accepted_record(Path(work.env["WORKFLOW_SPEC_BINDING_FILE"]), work.context["round"])
    if record.is_file():
        # A retry after interruption may need to finish publishing the first acceptance.
        _publish_once(target, record.read_bytes())
        return already
    if target.exists():
        return _reject(work.env, work.context["agent"], work.binding.spec.id, None,
                       [{"code": "unverified_submit", "severity": "block", "msg": "submit has no acceptance record"}])
    dec = decision(work, args, "submit")
    findings = [asdict(f) for f in dec.findings]
    if not dec.ok:
        return _reject(work.env, work.context["agent"], work.binding.spec.id, dec.outcome, findings)
    payload = normalize_submit_payload(work.binding, args, mode="tool")
    payload.update(submitted_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), protocol=3,
                   agent=work.context["agent"], spec_version=work.binding.spec.version,
                   spec_id=work.binding.spec.id, binding_hash=work.binding.binding_hash, gate_digest=dec.gate_digest)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    first = _publish_once(record, data)
    # Separate inodes: changing the live or archived copy cannot change the host witness.
    _publish_once(target, data if first else record.read_bytes())
    if not first:
        return already
    return {"ok": True, "accepted": True, "warnings": findings}


_SUBJECT = {"enum": ["bound", "node_produces"]}
_SLOT = {"type": "string"}
_HELPERS = {
    "spec_inspect": (inspect, "Inspect the bound spec or declared node outputs.", {"subject": _SUBJECT}, []),
    "spec_validate": (validate, "Validate without submitting.", {"subject": _SUBJECT, "payload": {"type": "object"}}, []),
    "spec_scaffold": (scaffold, "Create a declared skeleton at its bound target.", {"slot": _SLOT}, []),
    "spec_render": (render, "Render a declared derived output.", {"slot": _SLOT}, ["slot"]),
}


def _call(name, schema, args):
    work = Work()
    if name not in work.visible:
        raise PermissionError(name)
    jsonschema.validate(args, schema)
    return _HELPERS[name][0](work, **args)


def create_server():
    work = Work()
    server = Server("harness_work")
    helpers = []
    for name, (_, desc, properties, required) in _HELPERS.items():
        if name in work.visible:
            schema = {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
            helpers.append(({"name": name, "description": desc, "inputSchema": schema}, partial(_call, name, schema)))
    register_submit(server, work.binding, submit, helpers=helpers)
    return server


async def main():
    server = create_server()
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
