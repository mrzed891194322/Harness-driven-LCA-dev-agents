"""Helpers for binding-driven submit MCP (§3.7)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from backend.workflow.config import Spec
from harness.tools.shared.spec_runtime.binding import SpecBinding, compile_binding, submit_route_description


def load_binding_document(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("spec_binding.json 必须是对象")
    return data


def trusted_spec(root: Path, spec_id: str) -> Spec:
    """Resolve a host binding identity exclusively in the configured spec roots."""
    from backend.workflow import layout
    from backend.workflow.config import load_spec

    if not isinstance(spec_id, str) or not spec_id or Path(spec_id).name != spec_id or spec_id in (".", ".."):
        raise ValueError(f"invalid bound spec id: {spec_id!r}")
    legacy = spec_id.endswith(".yaml")
    if legacy:
        spec_id = spec_id.removesuffix(".yaml")
    root = root.resolve(strict=True)
    matches = []
    for rel in layout.spec_scan_dirs():
        base = root / rel
        for candidate in (base / spec_id / "spec.yaml", base / f"{spec_id}.yaml"):
            if candidate.is_file():
                if candidate.resolve() != candidate or not candidate.is_relative_to(root):
                    raise ValueError(f"spec outside authorized root: {spec_id}")
                if candidate == base / spec_id / "spec.yaml":
                    if legacy:
                        continue
                    matches.append(candidate.parent)
                else:
                    matches.append(candidate)
                break
    if len(matches) != 1:
        raise ValueError(f"expected one authorized spec for {spec_id!r}, found {len(matches)}")
    return load_spec(root, matches[0].relative_to(root).as_posix())


def document_to_binding(root: Path, doc: dict[str, Any]) -> SpecBinding:
    identity = doc["spec"]
    # Select the rollback format from host metadata. Never resolve a JSON-supplied path.
    ref = identity["id"]
    if identity.get("version") == "0.0.0-legacy":
        ref += ".yaml"
    spec = trusted_spec(root, ref)
    if identity.get("format", spec.format) != spec.format:
        raise ValueError("invalid bound spec format")
    binding = compile_binding(spec, list(doc["outcomes"]), root=root)
    if binding.binding_hash != doc.get("binding_hash"):
        raise ValueError("binding_drift")
    return binding


def accepted_record(binding_path: Path, round_no: int) -> Path:
    """First accepted envelope, in the host-owned turn directory outside agent write roots."""
    return binding_path.with_name(f"accepted-{int(round_no)}.json")


def repo_root_from_env() -> Path:
    value = os.environ.get("WORKFLOW_REPO_ROOT")
    if not value or not Path(value).is_absolute() or not (Path(value) / "harness/specs").is_dir():
        raise ValueError("WORKFLOW_REPO_ROOT must identify the host repository")
    return Path(value).resolve()


def decision_to_errors(dec) -> list[str]:
    return [f.msg for f in dec.findings if f.severity != "warn"]


def submit_tool_descriptor(binding: SpecBinding) -> dict[str, Any]:
    desc = binding.tool_description or submit_route_description(binding)
    return {
        "name": binding.tool_name or "submit",
        "description": desc,
        "inputSchema": binding.input_schema,
    }


def register_submit(server: Any, binding: SpecBinding, handler: Any, *, helpers=()) -> None:
    """Register the current host-bound submit descriptor and JSON call handler."""
    import mcp.types as types

    tool = submit_tool_descriptor(binding)

    descriptors = [tool, *(descriptor for descriptor, _ in helpers)]
    handlers = {descriptor["name"]: callback for descriptor, callback in helpers}
    handlers[tool["name"]] = handler

    async def _list_tools(_req, _params):
        return types.ListToolsResult(tools=[types.Tool(**d) for d in descriptors])

    async def _call_tool(_req, params: types.CallToolRequestParams):
        if params.name not in handlers:
            raise ValueError(f"unknown tool {params.name!r}")
        raw = params.arguments if isinstance(params.arguments, dict) else {}
        result = handlers[params.name](dict(raw))
        text = json.dumps(result, ensure_ascii=False)
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    server.add_request_handler("tools/list", types.PaginatedRequestParams, _list_tools)
    server.add_request_handler("tools/call", types.CallToolRequestParams, _call_tool)