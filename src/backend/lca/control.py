"""Role-scoped project tools. Only an accepted action creates the Pi turn receipt."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .storage import Project, atomic_json, load_json, safe_id


def _object(**properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


_TEXT = {"type": "string", "minLength": 1, "pattern": r"\S"}
_CHANGE = {
    **_object(
        op={"enum": ["add", "replace", "remove"]}, path={"type": "string"}, value={}
    ),
    "required": ["op", "path"],
}


def descriptors(spec: dict, actor: str) -> dict:
    """One declaration for Pi permission policy, MCP discovery and tool enforcement."""
    role = spec["agents"][actor]
    tools = {
        "read": (
            "读取当前稿，并记录本次读取的修订号。传 source 读授权资料，传 input 读绑定输入。"
            "offset 和 limit 可分页读取长资料。",
            _object(
                source=_TEXT,
                input=_TEXT,
                offset={"type": "integer", "minimum": 0},
                limit={"type": "integer", "minimum": 1, "maximum": 64000},
            ),
        ),
        "inspect_schema": ("读取目标主文件的 JSON Schema。", _object()),
        "validate": ("检查当前稿格式和引用，不交卷。", _object()),
        "pause": (
            "说明缺少的资料或阻塞原因，暂停并保留工作稿。",
            {**_object(reason=_TEXT), "required": ["reason"]},
        ),
    }
    if role.get("write"):
        tools["edit"] = (
            "先 read 当前稿，再以 JSON Patch 数组 changes 修改。支持 add、replace、remove。"
            "path 为空字符串可 replace 整份数据。保留已有记录和依据。",
            {
                **_object(changes={"type": "array", "minItems": 1, "items": _CHANGE}),
                "required": ["changes"],
            },
        )
    if role.get("contacts"):
        tools["send"] = (
            "向指定联系人传递问题或结果，结束本回合。",
            {
                **_object(
                    to={"type": "string", "enum": role["contacts"]}, message=_TEXT
                ),
                "required": ["to", "message"],
            },
        )
    if actor == spec["delivery"]["by"]:
        tools["deliver"] = (
            "无参提交当前主文件。接收后完成本节点。拒收时查看错误并自行决定怎样继续。",
            _object(),
        )
    return {
        k: {"name": k, "description": desc, "inputSchema": schema}
        for k, (desc, schema) in tools.items()
    }


class Control:
    """The actor, owner, paths and last-read revision are never tool arguments."""

    def __init__(self, project: Project, spec: dict, actor: str, turn: Path):
        self.project = project
        self.spec = spec
        self.actor = actor
        self.turn = turn
        self.submission = turn / "accepted.json"
        self.rejections = turn / "rejected.jsonl"
        self.tools = descriptors(spec, actor)
        self.revision: int | None = None

    def validate(self, data: dict) -> list[dict]:
        from .definitions import validate

        return validate(data, self.spec["schema"], self.spec["metadata"])

    def call(self, name: str, /, **args) -> dict:
        if self.submission.exists() or (self.turn / "closed").exists():
            return {"ok": False, "error": "当前回合已结束。"}
        try:
            if name not in self.tools:
                raise ValueError("本角色没有该操作权限。")
            error = next(
                Draft202012Validator(self.tools[name]["inputSchema"]).iter_errors(args),
                None,
            )
            if error:
                raise ValueError(f"{error.json_path}: {error.message}")
            result = self._invoke(name, args)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            result = {"ok": False, "error": str(exc)}
        if name in {"send", "pause", "deliver"} and not result.get("ok"):
            with self.rejections.open("a", encoding="utf-8") as out:
                out.write(
                    json.dumps({"tool": name, **result}, ensure_ascii=False) + "\n"
                )
        return result

    def _read(self, args: dict) -> dict:
        if "source" in args and "input" in args:
            raise ValueError("每次读取请选择一个输入或一个资料。")
        if "source" in args:
            source = next(
                (s for s in self.spec["sources"] if s["id"] == args["source"]), None
            )
            if source is None:
                raise ValueError("没有绑定该资料。")
            if self.project.workspace:
                raw = self.project._file(f"sources/{safe_id(source['id'])}/raw")
                if Path(source["path"]) != raw:
                    raise ValueError("资料不在本次工作区")
            from .sources import read_source

            return {
                "ok": True,
                **read_source(source, args.get("offset", 0), args.get("limit", 16000)),
            }
        if "input" in args:
            data = self.spec["inputs"][args["input"]]
            result = {"ok": True, "data": data}
        else:
            result = {"ok": True, **self.project.read(self.spec["key"])}
            self.revision = result["revision"]
        if "offset" in args or "limit" in args:
            text = json.dumps(result.pop("data"), ensure_ascii=False)
            start, size = args.get("offset", 0), args.get("limit", 16000)
            result.update(
                text=text[start : start + size], offset=start, total=len(text)
            )
        return result

    def _invoke(self, name: str, args: dict) -> dict:
        key, owner = self.spec["key"], self.spec["owner"]
        if name == "read":
            return self._read(args)
        if name == "inspect_schema":
            return {"ok": True, "schema": self.spec["schema"]}
        if name == "validate":
            errors = self.validate(self.project.read(key)["data"])
            return {"ok": True, "valid": not errors, "errors": errors}
        if name == "edit":
            if self.revision is None:
                raise ValueError("请先用 read() 读取当前工作稿。")
            updated = self.project.edit(
                key, owner, self.revision, args["changes"], self.actor
            )
            self.revision = updated["revision"]
            return {"ok": True, "revision": self.revision}
        action: dict[str, Any] = {"actor": self.actor, "tool": name}
        if name == "deliver":
            if self.revision is None:
                raise ValueError("请先用 read() 读取当前工作稿。")
            receipt = self.project.deliver(
                key,
                owner,
                self.revision,
                self.validate,
                checkpoint=self.spec["checkpoint"],
                metadata={**self.spec["metadata"], "agent": self.actor},
            )
            if not receipt["accepted"]:
                return {"ok": False, "accepted": False, "errors": receipt["errors"]}
            action["receipt"] = receipt
        elif name in {"send", "pause"}:
            action.update(args)
        else:
            raise ValueError("不支持的操作。")
        # Pi observes this path, even before returning from a tool call. Publish last.
        atomic_json(self.submission, action)
        return {"ok": True, "accepted": True, **action}


async def serve(control: Control) -> None:
    import mcp.types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    server = Server("harness_control")

    async def list_tools(_req, _params):
        return types.ListToolsResult(
            tools=[types.Tool(**d) for d in control.tools.values()]
        )

    async def call_tool(_req, params):
        result = control.call(params.name, **(params.arguments or {}))
        return types.CallToolResult(
            is_error=not result["ok"],
            content=[
                types.TextContent(
                    type="text", text=json.dumps(result, ensure_ascii=False)
                )
            ],
        )

    server.add_request_handler("tools/list", types.PaginatedRequestParams, list_tools)
    server.add_request_handler("tools/call", types.CallToolRequestParams, call_tool)
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


def main() -> None:
    path = Path(os.environ["LCA_TURN_CONTEXT"])
    ctx = load_json(path)
    project = Project(
        Path(ctx["root"]),
        ctx["spec"]["project_id"],
        workspace=ctx["spec"].get("workspace", False),
    )
    asyncio.run(serve(Control(project, ctx["spec"], ctx["actor"], path.parent)))


if __name__ == "__main__":
    main()
