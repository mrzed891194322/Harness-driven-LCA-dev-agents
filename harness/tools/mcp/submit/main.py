# ruff: noqa: E402
"""Fixed workflow submit tool (binding-aware; MCP schema stays HEAD-flat)."""
from __future__ import annotations

import json
import os
import time
import tempfile
from pathlib import Path
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from harness.tools.shared.spec_runtime.submit_evaluate import evaluate, normalize_submit_payload
from harness.tools.shared.spec_runtime.submit_tool import (
    decision_to_errors,
    document_to_binding,
    load_binding_document,
    register_submit,
    repo_root_from_env,
)
from harness.tools.mcp.submit.schemas import validate

mcp = MCPServer("submit", instructions="完成本轮工作后调用 submit 一次。未用到的可选参数请省略，不要传 null。")

KIND = os.environ.get("WORKFLOW_SUBMIT_KIND", "artifact")
_BINDING_PATH = os.environ.get("WORKFLOW_SPEC_BINDING_FILE")


def _context() -> dict:
    for key in ("WORKFLOW_WORK_CONTEXT", "WORKFLOW_SUBMIT_CONTEXT"):
        path = os.environ.get(key)
        if path:
            try:
                raw = json.loads(Path(path).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ToolError(f"submit 上下文不可读：{exc}") from exc
            if not isinstance(raw, dict):
                raise ToolError("submit 上下文必须是对象")
            return raw
    return {}


def _reject(errors: list[str]) -> dict:
    path = os.environ.get("WORKFLOW_REJECTIONS_FILE")
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "errors": errors[:20]},
                    ensure_ascii=False,
                )
                + "\n"
            )
    return {
        "ok": False,
        "accepted": False,
        "errors": errors[:20],
        "message": "提交未被接受：先修正这些问题，再重新调用 submit。",
    }


def _accept(payload: dict) -> dict:
    ctx = _context()
    doc = None
    if _BINDING_PATH or ctx.get("protocol") == 3:
        try:
            root = repo_root_from_env()
            if not _BINDING_PATH:
                raise ValueError("missing host spec binding")
            doc = load_binding_document(_BINDING_PATH)
            binding = document_to_binding(root, doc)
            if ctx.get("protocol") != 3 or ctx.get("binding_hash") != binding.binding_hash:
                raise ValueError("binding_hash 与宿主不一致")
            dec = evaluate(binding, payload, ctx, mode="tool", repo_root=root)
            if not dec.ok:
                return _reject(decision_to_errors(dec))
            payload = normalize_submit_payload(binding, payload, mode="tool")
        except (OSError, KeyError, ValueError, TypeError) as exc:
            return _reject([str(exc)])
    else:
        errors = validate(KIND, payload, ctx)
        if errors:
            return _reject(errors)
    path = os.environ.get("WORKFLOW_SUBMIT_FILE")
    if not path:
        raise ToolError("WORKFLOW_SUBMIT_FILE 未设置，无法落盘 submit.json")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent, prefix=".submit-", delete=False
    ) as fh:
        tmp = Path(fh.name)
        try:
            meta = {**payload, "submitted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
            if doc is not None:
                meta["spec_id"] = (doc.get("spec") or {}).get("id")
                meta["binding_hash"] = doc.get("binding_hash")
                meta["protocol"] = 3
            json.dump(meta, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
            try:
                os.link(tmp, target)
            except FileExistsError:
                return {
                    "ok": True,
                    "accepted": False,
                    "already_submitted": True,
                    "message": "本轮已有已接受提交；保留首次提交，等待宿主交接。",
                }
        finally:
            tmp.unlink(missing_ok=True)
    return {"ok": True, "accepted": True, "message": "已提交，本轮结束，请停止调用工具。"}


def _pick(**fields) -> dict:
    return {k: v for k, v in fields.items() if v not in (None, "", [])}


def _run(payload: dict) -> dict:
    try:
        return _accept(_pick(**payload))
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"submit 内部错误：{type(exc).__name__}: {exc}") from exc


if KIND == "verdict":

    @mcp.tool(
        description="审核者提交结论。verdict=approve（可附 summary）| reject（issues 逐条 where/problem/expected）"
        "| approve_redo_upstream（仅当执行者请求回溯且符合 <redo_policy>，可附 comment）| terminate（reason ≥20 字）。"
        "未用到的可选参数请省略，不要传 null。"
    )
    def submit(
        verdict: Literal["approve", "reject", "approve_redo_upstream", "terminate"],
        summary: str | None = None,
        issues: list[dict] | None = None,
        comment: str | None = None,
        reason: str | None = None,
    ) -> dict:
        return _run(dict(verdict=verdict, summary=summary, issues=issues, comment=comment, reason=reason))

else:

    @mcp.tool(
        description="主 agent 交付。status=done（summary + artifacts 列出全部交付物路径）| blocked（reason ≥20 字）| "
        "redo_upstream（须符合 <redo_policy>）| assign_executor / assign_reviewer（编排中枢派工，非终态）。"
        "未用到的可选参数请省略，不要传 null。"
    )
    def submit(
        status: Literal["done", "blocked", "redo_upstream", "assign_executor", "assign_reviewer"],
        summary: str | None = None,
        artifacts: list[str] | None = None,
        reason: str | None = None,
        target_node: str | None = None,
        artifact: str | None = None,
        field: str | None = None,
        evidence: str | None = None,
        requested_change: str | None = None,
    ) -> dict:
        return _run(
            dict(
                status=status,
                summary=summary,
                artifacts=artifacts,
                reason=reason,
                target_node=target_node,
                artifact=artifact,
                field=field,
                evidence=evidence,
                requested_change=requested_change,
            )
        )


async def _run_bound_server():
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    binding = document_to_binding(repo_root_from_env(), load_binding_document(_BINDING_PATH))
    server = Server("submit")
    register_submit(server, binding, _accept)
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


if __name__ == "__main__":
    if _BINDING_PATH:
        import asyncio

        asyncio.run(_run_bound_server())
    else:
        mcp.run()
