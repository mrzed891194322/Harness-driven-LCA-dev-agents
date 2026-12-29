"""Role-scoped project tools. Only an accepted action creates the Pi turn receipt."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from . import (
    access,
    calculations,
    handoff,
    mapping_actions,
    mapping_receipts,
    shared_notes,
)
from .pages import document, encode, fits
from .storage import Project, atomic_json, load_json, safe_id


def _object(**properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


_TEXT = {"type": "string", "minLength": 1}
_PAGE = {
    "offset": {"type": "integer", "minimum": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": 64000},
}
_IDS = {"type": "array", "items": _TEXT, "minItems": 1, "uniqueItems": True}
_MESSAGE = {"type": "string", "minLength": 2, "maxLength": 4000}


def readable_sources(spec: dict) -> list[dict]:
    sources = list(spec.get("sources", []))
    if spec.get("annotations"):
        sources.append(spec["annotations"])
    return sources


def source_catalog(spec: dict) -> list[dict]:
    """Only aliases, immutable references and user annotations enter model context."""
    return [
        {
            "alias": f"S{i}",
            **{k: s.get(k, "") for k in ("id", "name", "note", "sha256")},
        }
        for i, s in enumerate(readable_sources(spec), 1)
    ]


def _choice(values: list[str]) -> dict:
    return {"type": "string", "enum": values} if values else _TEXT


_CHANGE = {
    **_object(
        op={"enum": ["add", "replace", "remove"]}, path={"type": "string"}, value={}
    ),
    "required": ["op", "path"],
}


def descriptors(spec: dict, actor: str) -> dict:
    """One declaration for Pi permission policy, MCP discovery and tool enforcement."""
    role = spec["agents"][actor]
    aliases = [v for s in source_catalog(spec) for v in (s["alias"], s["id"])]
    type_rule = spec.get("schema", {}).get("properties", {}).get("type")
    is_mapping = isinstance(type_rule, dict) and type_rule.get("const") in (
        "mapping@3",
        "mapping@4",
    )
    receipt_arg = (
        {
            "calculation_id": {"type": "string", "pattern": "^calc_[0-9a-f]{24}$"},
            "provider_receipt_id": {
                "type": "string",
                "pattern": "^provider_[0-9a-f]{24}$",
            },
        }
        if is_mapping
        else {}
    )
    tools = {
        "check_access": (
            "只查询操作权限与有权限的直接联系人，不执行。operation 如 deliver、edit、calculation.convert。",
            {
                **_object(operation={**_TEXT, "maxLength": 160}),
                "required": ["operation"],
            },
        ),
        "read": (
            "read() 读当前稿。input 选只读输入，source 选非 PDF 资料。"
            "index=true 查行 ID，item_ids 取行。长结果拼接 text，保持原参数并传 next_offset 为 offset，直到 has_more=false。仅主稿可传 revision，读 input、source 时省略。"
            + (
                "用 provider_receipt_id 或 calculation_id 只读本轮对应回执。"
                if is_mapping
                else ""
            ),
            _object(
                source=_choice(aliases),
                input=_choice(list(spec.get("inputs", {}))),
                item_ids=_IDS,
                index={"type": "boolean"},
                revision={"type": "integer", "minimum": 0},
                **receipt_arg,
                **_PAGE,
            ),
        ),
        "inspect_schema": (
            "读取目标结构。传 path 查看当前对象的字段、缺项和约束，values 可试填条件，不写稿。空串为根，数组末尾用 /-。也可传点分路径，用 [] 预览新增行。可只传 field=字段名 查所在对象，无需路径。长结果用 next_offset 续读。",
            _object(
                path={"type": "string"}, field=_TEXT, values={"type": "object"}, **_PAGE
            ),
        ),
        "validate": ("检查当前稿格式和引用，不交卷。", _object()),
        "pause": (
            "说明缺少的资料或阻塞原因，暂停并保留工作稿。",
            {**_object(reason=_MESSAGE), "required": ["reason"]},
        ),
    }
    if role.get("review"):
        tools["review"] = (
            "读取主稿后登记复核意见。item_ids 留空时针对整稿，note 说明核查依据与范围。意见绑定所读修订，不交卷。",
            {
                **_object(
                    verdict=_choice(["checked", "disputed", "uncertain"]),
                    note=_MESSAGE,
                    item_ids=_IDS,
                ),
                "required": ["verdict", "note"],
            },
        )
    if is_mapping and type_rule["const"] == "mapping@4":
        mode = role.get("mapping_tools", "legacy")
        if mode == "candidates" or role.get("write"):
            tools.update(
                mapping_actions.descriptors(
                    aliases,
                    spec["schema"],
                    mode,
                    bound="inventory" in spec.get("inputs", {}),
                )
            )
    if role.get("write"):
        tools["edit"] = (
            "先 read() 当前稿。可传 path 与 fields 局部填写对象，字段由 inspect_schema(path) 查看。"
            "或只传 changes 执行 JSON Patch (add、replace、remove)，不混用。保留已有记录和依据。",
            _object(
                path={"type": "string"},
                fields={"type": "object", "minProperties": 1},
                changes={"type": "array", "minItems": 1, "items": _CHANGE},
            ),
        )
    sharing = role.get("shared_notes", [])
    note_id = {"type": "string", "pattern": shared_notes.ID_PATTERN}
    if "read" in sharing:
        tools["shared_read"] = (
            "只读本任务的共享临时记录。不传编号列出文件，传 note_id 读正文，长内容用 next_offset 续读。不是已核验证据。",
            _object(note_id=note_id, **_PAGE),
        )
    if "write" in sharing:
        tools["shared_write"] = (
            "在本任务共享区新建文本、CSV、JSON 或 Markdown。不得覆盖或执行。只放所有共享岗位可见的内容。返回 note_id。",
            {
                **_object(
                    name={**_TEXT, "maxLength": shared_notes.MAX_NAME},
                    text={**_TEXT, "maxLength": shared_notes.MAX_CHARS},
                ),
                "required": ["name", "text"],
            },
        )
    if role.get("contacts"):
        readable = any(
            "read" in spec["agents"][other].get("shared_notes", [])
            for other in role["contacts"]
        )
        extras = {}
        if "read" in sharing and readable:
            extras["note_ids"] = {**_IDS, "items": note_id, "maxItems": 8}
        if receipt_arg:
            extras["receipt_ids"] = {
                **_IDS,
                "items": {
                    "type": "string",
                    "pattern": "^(calc|provider)_[0-9a-f]{24}$",
                },
                "maxItems": 32,
            }
        message = {**_MESSAGE}
        if readable and "write" in sharing:
            message["maxLength"] = shared_notes.MAX_CHARS
        tools["send"] = (
            "向联系人发简要问题或结论，结束本回合。可附已有行或回执等引用，交接不改变授权。"
            + (
                "超过 4000 字的消息自动存共享区，接收人须有共享读取权。"
                if message["maxLength"] > 4000
                else ""
            ),
            {
                **_object(
                    to={"type": "string", "enum": role["contacts"]},
                    message=message,
                    item_ids={**_IDS, "maxItems": 32},
                    **extras,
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
        self.implicit_read = False

    def validate(
        self,
        data: dict,
        records: dict | None = None,
        mapping_export: dict | None = None,
        *,
        draft_row: bool = False,
    ) -> list[dict]:
        from .definitions import validate

        metadata = self.spec["metadata"]
        if (
            "inventory" in self.spec.get("inputs", {})
            and isinstance(data, dict)
            and data.get("type") in ("mapping@2", "mapping@3", "mapping@4")
        ):
            # Pass the actual read-only rows to the checks, not a second copy in
            # the manifest or editable quantities supplied by the agent.
            rows = self.spec["inputs"]["inventory"]["data"]["items"]
            metadata = {**metadata, "inventory_rows": {row["id"]: row for row in rows}}
            basis = self.spec["inputs"]["inventory"].get("reference_flow")
            if basis and all(k in basis for k in ("name", "quantity", "unit")):
                metadata["inventory_basis"] = basis
        errors = validate(data, self.spec["schema"], metadata)
        if draft_row:
            # map_item may precede the database declaration and other related rows.
            # Only defer cross-row decisions here. Summary and delivery recheck all.
            errors = [
                e
                for e in errors
                if not (
                    (
                        e["path"] == "/context/database_status"
                        and data["context"].get("database_status") == "unknown"
                    )
                    or e["code"] == "forward_link"
                )
            ]
        if (
            not errors
            and isinstance(data, dict)
            and data.get("type") in ("mapping@3", "mapping@4")
        ):
            from .cell_evidence import check_cells

            errors = check_cells(self.project, data, metadata)
            if errors:
                return errors
            used = records if records is not None else {}
            errors = mapping_receipts.collect(
                self.project,
                self.spec["run_id"],
                data,
                metadata,
                used,
                mapping_export if mapping_export is not None else {},
            )
            if not errors and data["type"] == "mapping@4":
                from .cell_evidence import check_calculation_inputs

                return check_calculation_inputs(self.project, metadata, used)
            return errors
        if errors or data.get("type") != "foreground@4":
            return errors
        folder = calculations.directory(self.project, self.spec["run_id"])
        return calculations.collect(
            folder, data, records if records is not None else {}
        )

    def call(self, name: str, /, **args) -> dict:
        if self.submission.exists() or (self.turn / "closed").exists():
            return {"ok": False, "error": "当前回合已结束。"}
        try:
            if name not in self.tools:
                denial = access.check(self.spec, self.actor, name)
                if denial["allowed"]:
                    # A business grant must still use its own server, never a control proxy.
                    return {"ok": False, "error": "请使用该操作所属的已授权工具服务。"}
                return {"ok": False, **denial}
            error = next(
                Draft202012Validator(self.tools[name]["inputSchema"]).iter_errors(args),
                None,
            )
            if error:
                if name == "read" and error.validator == "enum":
                    raise ValueError(
                        f"{error.json_path} 未绑定。请使用完整编号，可选 {error.validator_value[:12]}"
                    )
                raise ValueError(f"{error.json_path}: {error.message[:350]}")
            result = self._invoke(name, args)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            result = {"ok": False, "error": str(exc)[:750]}
        if not fits(result):
            # Never let Pi replace a long receipt or validation error with a temp path.
            if "errors" in result:
                errors = result["errors"]
                result["error_count"] = len(errors)
                while result["errors"] and not fits(result):
                    result["errors"].pop()
                if not fits(result):
                    result = {"ok": False, "error": "请检查校验错误，分批修正。"}
            elif "receipt" in result:
                receipt = result["receipt"]
                result["receipt"] = {
                    k: receipt[k]
                    for k in ("accepted", "version", "digest", "revision", "checkpoint")
                }
            else:
                result = {"ok": False, "error": "内容过长，请分批处理。"}
        if name in {"send", "pause", "deliver"} and not result.get("ok"):
            with self.rejections.open("a", encoding="utf-8") as out:
                out.write(
                    json.dumps({"tool": name, **result}, ensure_ascii=False) + "\n"
                )
        return result

    def _read(self, args: dict) -> dict:
        # Frozen inputs do not have a draft revision. Never let this read
        # grant write access to the current revision, even if a client sends one.
        if {"source", "input", "provider_receipt_id", "calculation_id"}.intersection(
            args
        ):
            args = {k: v for k, v in args.items() if k != "revision"}
        if calc := args.get("calculation_id"):
            if set(args) - {"calculation_id", "offset", "limit"}:
                raise ValueError("计算回执仅与 offset 和 limit 合用。")
            try:
                record = calculations.read_record(
                    calculations.directory(self.project, self.spec["run_id"]), calc
                )
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise ValueError("未找到本轮计算回执，请核对编号。") from exc
            return document(record, args, field="calculation")
        if rid := args.get("provider_receipt_id"):
            if set(args) - {"provider_receipt_id", "offset", "limit"}:
                raise ValueError("供方回执仅与 offset 和 limit 合用。")
            folder = mapping_receipts.directory(self.project, self.spec["run_id"])
            return document(
                mapping_receipts.read_provider(folder, rid), args, field="provider"
            )
        if "source" in args and "input" in args:
            raise ValueError("每次读取请选择一个输入或一个资料。")
        if "source" in args:
            if set(args) - {"source", "offset", "limit"}:
                raise ValueError("资料读取只接受 source、offset、limit。")
            for entry, src in zip(
                source_catalog(self.spec), readable_sources(self.spec), strict=True
            ):
                if args["source"] in (entry["alias"], entry["id"]):
                    source = src
                    break
            else:
                raise ValueError("没有绑定该资料，请查看授权资料编号。")
            if self.project.workspace:
                raw = self.project._file(f"sources/{safe_id(source['id'])}/raw")
                if Path(source["path"]) != raw:
                    raise ValueError("资料不在本次工作区")
            from .sources import read_source

            return read_source(source, args.get("offset", 0), args.get("limit", 16000))
        if "input" in args:
            if args["input"] not in self.spec["inputs"]:
                raise ValueError("只读输入无需 revision，请使用本轮已绑定的输入名。")
            return document(self.spec["inputs"][args["input"]], args)
        current = self.project.read(self.spec["key"])
        revision = current["revision"]
        if "revision" in args and args["revision"] != revision:
            raise ValueError("修订已变更，请重新读取主稿。")
        result = document(current["data"], args, revision=revision)
        self.revision = revision
        self.implicit_read = False
        return result

    def _invoke(self, name: str, args: dict) -> dict:
        key, owner = self.spec["key"], self.spec["owner"]
        if name == "check_access":
            return {
                "ok": True,
                **access.query(self.spec, self.actor, args["operation"]),
            }
        if name == "shared_write":
            return shared_notes.write(self.project, self.spec, self.actor, **args)
        if name == "shared_read":
            return shared_notes.read(self.project, self.spec, **args)
        if name == "read":
            return self._read(args)
        if self.implicit_read and name in {"edit", "review", "deliver"}:
            raise ValueError(
                "前序操作由工具自动读取。通用编辑、复核或交卷前请用 read() 核对主稿。"
            )
        if name == "inspect_schema":
            if "field" in args:
                from .schema_fields import find_fields

                if "path" in args or "values" in args:
                    raise ValueError("field 仅与分页参数合用。")
                return document(
                    find_fields(self.spec["schema"], args["field"]),
                    args,
                    field="schema",
                )
            if "path" in args:
                from .schema_fields import preview

                current = self.project.read(key)
                info = preview(
                    self.spec["schema"],
                    current["data"],
                    args["path"],
                    args.get("values"),
                )
                info["writable"] = "edit" in self.tools and not info["readOnly"]
                return document(
                    info, args, field="schema", revision=current["revision"]
                )
            if "values" in args:
                raise ValueError("试填 values 需要对象 path。")
            return document(self.spec["schema"], args, field="schema")
        if name == "validate":
            details = {}
            errors = self.validate(
                self.project.read(key)["data"], mapping_export=details
            )
            result = {"ok": True, "valid": not errors, "errors": errors}
            if details.get("mapping_warnings"):
                result["mapping_warnings"] = details["mapping_warnings"]
            return result
        if name in mapping_actions.OPERATIONS:
            return mapping_actions.write(self, name, args)
        if name == "edit":
            if self.revision is None:
                raise ValueError("请先用 read() 读取当前工作稿。")
            if set(args) == {"path", "fields"}:
                from .schema_fields import changes, object_path

                patch = changes(
                    self.spec["schema"],
                    self.project.read(key)["data"],
                    object_path(args["path"]),
                    args["fields"],
                )
            elif set(args) == {"changes"}:
                patch = args["changes"]
            else:
                raise ValueError("请传 path 及 fields，或单独传 changes。")
            updated = self.project.edit(key, owner, self.revision, patch, self.actor)
            self.revision = updated["revision"]
            return {"ok": True, "revision": self.revision}
        if name in ("send", "pause", "review"):
            field = {"send": "message", "pause": "reason", "review": "note"}[name]
            if sum(c.isalnum() for c in args[field]) < 2:
                raise ValueError("说明过短或只有符号。请写明任务、对象和问题。")
        if name == "review":
            if self.revision is None:
                raise ValueError("请先读取本次复核的主稿。")
            if len(encode(args).encode()) > 14000:
                raise ValueError("复核范围过大，请分批登记或针对整稿。")
            record = self.project.review(key, owner, self.revision, self.actor, **args)
            return {"ok": True, "review": record}
        action: dict[str, Any] = {"actor": self.actor, "tool": name}
        if name == "deliver":
            if self.revision is None:
                raise ValueError("请先用 read() 读取当前工作稿。")
            records = {}
            mapping_export = {}
            receipt = self.project.deliver(
                key,
                owner,
                self.revision,
                lambda data: self.validate(data, records, mapping_export),
                mapping_export=mapping_export,
                calculations=records,
                checkpoint=self.spec["checkpoint"],
                metadata={**self.spec["metadata"], "agent": self.actor},
            )
            if not receipt["accepted"]:
                return {"ok": False, "accepted": False, "errors": receipt["errors"]}
            action["receipt"] = receipt
        elif name in {"send", "pause"}:
            if name == "send":
                args = handoff.prepare(self, args)
            if not fits({"ok": True, "accepted": True, **action, **args}):
                raise ValueError("说明过长，请缩短说明后重试。")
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
            content=[types.TextContent(type="text", text=encode(result))],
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
