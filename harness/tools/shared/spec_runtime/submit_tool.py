"""Helpers for binding-driven submit MCP (§3.7)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from harness.tools.shared.spec_runtime.binding import SpecBinding, compile_binding


def load_binding_document(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("spec_binding.json 必须是对象")
    return data


def document_to_binding(root: Path, doc: dict[str, Any]) -> SpecBinding:
    from backend.workflow.config import load_spec

    spec_path = (doc.get("spec") or {}).get("path")
    if not spec_path:
        raise ValueError("binding 缺少 spec.path")
    spec = load_spec(root, spec_path)
    edges = sorted((doc.get("outcomes") or {}).keys())
    binding = compile_binding(spec, edges, root=root)
    tool = doc.get("tool") or {}
    if tool.get("input_schema"):
        binding.input_schema = tool["input_schema"]
    if doc.get("outcomes"):
        binding.outcomes = dict(doc["outcomes"])
    if doc.get("route_field"):
        binding.route_field = str(doc["route_field"])
    if doc.get("binding_hash"):
        binding.binding_hash = str(doc["binding_hash"])
    binding.review_target = bool((doc.get("spec") or {}).get("review_target"))
    return binding


def repo_root_from_env() -> Path:
    raw = os.environ.get("PYTHONPATH", "")
    if raw:
        first = raw.split(os.pathsep)[0]
        if first and Path(first).is_dir():
            return Path(first)
    return Path.cwd()


def decision_to_errors(dec) -> list[str]:
    return [f.msg for f in dec.findings]


def submit_tool_descriptor(binding: SpecBinding) -> dict[str, Any]:
    desc = binding.tool_description or f"submit routes: {', '.join(sorted(binding.outcomes))}"
    return {
        "name": binding.tool_name or "submit",
        "description": desc,
        "inputSchema": binding.input_schema,
    }


def register_submit(server: Any, binding: SpecBinding, handler: Any) -> None:
    """Register single ``submit`` on ``mcp.server.lowlevel.Server`` (§3.7).

    ``harness/tools/mcp/submit/main.py`` still runs the high-level ``MCPServer`` wrapper;
    this helper is the shared lowlevel path for ``harness_work`` and tests.
    """
    import mcp.types as types

    tool = submit_tool_descriptor(binding)

    async def _list_tools(_req, _params):
        return types.ListToolsResult(tools=[types.Tool(**tool)])

    async def _call_tool(_req, params: types.CallToolRequestParams):
        if params.name != tool["name"]:
            raise ValueError(f"unknown tool {params.name!r}")
        raw = params.arguments if isinstance(params.arguments, dict) else {}
        result = handler(dict(raw))
        text = json.dumps(result, ensure_ascii=False)
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    server.add_request_handler("tools/list", types.PaginatedRequestParams, _list_tools)
    server.add_request_handler("tools/call", types.CallToolRequestParams, _call_tool)