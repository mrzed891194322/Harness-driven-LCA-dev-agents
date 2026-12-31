"""Role-scoped project tools. Only an accepted action creates the Pi turn receipt."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from . import (
    calculations,
    mapping_actions,
    mapping_receipts,
    output_evidence,
    schema_fields,
    shared_notes,
    tool_groups,
)
from .pages import document, encode, fits
from .storage import REVIEW_WARNING, Project, atomic_json, load_json, safe_id


def _object(**properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


_TEXT = {"type": "string", "minLength": 1}
_READ_DRAFT = (
    "请先用 read() 读取当前工作稿。参数只传 {}，不要传 source、index 或 revision。"
)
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


_READ_TARGETS = {
    "source": "read_source",
    "input": "read_input",
    "calculation_id": "read_receipt",
    "provider_receipt_id": "read_receipt",
}


def _edit_options(spec: dict, role: dict, contract: str | None) -> dict:
    """Mount only operations allowed by the frozen output contract and role."""
    grants = set(role.get("controls") or ())
    tools = set(role.get("tools", ()))
    if (
        contract == "foreground@5"
        and role.get("grouped")
        and {"edit", "read", "read_source"} <= grants
        and spec.get("sources")
    ):
        from . import foreground_edit

        return foreground_edit.options(
            spec["schema"], receipts="read_receipt" in grants
        )
    if not {"edit", "read", "read_source", "read_receipt"} <= grants:
        return {}
    if contract == "model@1":
        from . import model_edit

        aliases = [
            v
            for i, s in enumerate(spec.get("sources", []), 1)
            for v in (f"S{i}", s["id"])
        ]
        return model_edit.options(aliases) if aliases else {}
    if "calculation.evaluate" not in tools:
        return {}
    options = {}
    if contract == "impact_analysis@1":
        from . import factor_edit

        options["factor_analysis"] = factor_edit.schema()
    if contract in ("system_lci@1", "impact_analysis@1") and (
        "control_openlca.read_system_result" in tools
    ):
        from . import solver_edit

        options["system_result"] = solver_edit.schema(
            analysis=contract == "impact_analysis@1"
        )
    return options


def _named_draft(spec, grants, aliases):
    # A source identifier always wins. Neither a source-only role nor an
    # unbound document may acquire the ability to read a draft this way.
    return (
        {"read", "read_source"} <= set(grants or ())
        and spec.get("schema", {}).get("properties", {}).get("type", {}).get("const")
        == "model@1"
        and spec.get("key")
        and spec["key"] not in aliases
    )


def descriptors(spec: dict, actor: str) -> dict:
    """One declaration for Pi permission policy, MCP discovery and tool enforcement."""
    role = spec["agents"][actor]
    grants = role.get("controls")
    explicit = grants is not None

    def allowed(name: str, legacy=True) -> bool:
        return name in grants if grants is not None else legacy

    aliases = [v for s in source_catalog(spec) for v in (s["alias"], s["id"])]
    type_rule = spec.get("schema", {}).get("properties", {}).get("type")
    is_mapping = isinstance(type_rule, dict) and type_rule.get("const") in (
        "mapping@3",
        "mapping@4",
        "model@1",
    )
    # Advertise only the read targets actually bound for this task.
    targets = {}
    if aliases and allowed("read_source"):
        sources = aliases
        hint = "原件编号，如 S1。读主稿只传空对象 {}。"
        if _named_draft(spec, grants, aliases):
            sources = [*aliases, spec["key"]]
            hint = f"原件如 S1。读主稿只传空对象 {{}}，也可指定 {spec['key']}。"
        targets["source"] = {**_choice(sources), "description": hint}
    if spec.get("inputs") and allowed("read_input"):
        targets["input"] = {
            **_choice(list(spec["inputs"])),
            "description": "只读输入名。",
        }
    if allowed("read_receipt", is_mapping):
        targets["calculation_id"] = {"type": "string", "pattern": "^calc_[0-9a-f]{24}$"}
        targets["provider_receipt_id"] = {
            "type": "string",
            "pattern": "^provider_[0-9a-f]{24}$",
        }
    tools = {
        "read": (
            "read() 读主稿，其他目标每次只指定一个，index 或 item_ids 用于索引主稿条目。",
            _object(
                **targets,
                item_ids=_IDS,
                index={"type": "boolean"},
                revision={"type": "integer", "minimum": 0},
                **_PAGE,
            ),
        ),
        "inspect_schema": (
            "传 field 查字段，传 path 看对象，values 可试填。",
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
    if not allowed("read"):
        if not targets:
            del tools["read"]
        else:
            props = tools["read"][1]["properties"]
            del props["revision"]
            if "input" not in targets:
                del props["index"], props["item_ids"]
            tools["read"] = ("指定一个已授权读取目标。", tools["read"][1])
    if allowed("review", role.get("review")):
        tools["review"] = (
            "登记所读版本的复核结论和依据，省略 item_ids 时针对整稿。",
            {
                **_object(
                    verdict=_choice(["checked", "disputed", "uncertain"]),
                    note=_MESSAGE,
                    item_ids=_IDS,
                ),
                "required": ["verdict", "note"],
            },
        )
    if (
        is_mapping
        and type_rule["const"] == "model@1"
        and allowed("build_model", False)
        and {"read", "read_source", "read_receipt", "edit"}.issubset(grants or [])
    ):
        tools["build_model"] = (
            "从核对过的整份稿新建前景和产品系统，写入已授权副本并求解基准。使用前先 read()，写入中断须核查记录。",
            _object(),
        )
    if is_mapping and type_rule["const"] in ("mapping@4", "model@1"):
        mode = "compact" if explicit else role.get("mapping_tools", "legacy")
        if explicit or mode == "candidates" or role.get("write"):
            tools.update(
                mapping_actions.descriptors(
                    aliases,
                    spec["schema"],
                    mode,
                    bound="inventory" in spec.get("inputs", {}),
                    allow_choice=allowed("map_select", False)
                    and allowed("read_receipt", False),
                )
            )
            if not allowed("read_input" if spec.get("inputs") else "read_source"):
                tools.pop("map_record", None)
            if not allowed("read_source"):
                tools["map_summary"][1]["properties"].pop("reference_flow", None)
    if allowed("edit", role.get("write")):
        options = _edit_options(
            spec, role, type_rule.get("const") if isinstance(type_rule, dict) else None
        )
        indexed = spec.get("schema", {}).get("x-lca-index")
        hint = "顶层只传 fields，子对象加 path。"
        if indexed:
            hint += "改行用 item_id 和 fields，删行只传 remove_id。"
        if "items" in options:
            hint = "新增清单行只传 items。" + hint
        elif "process" in options:
            hint = "工序只传 process，厂内流转只传 transfer。外购用 map_record。" + hint
        elif options:
            hint = "结果只传 " + " 或 ".join(options) + "，自动带入计算依据。" + hint
        else:
            hint += "高级补丁单独传 changes。"
        tools["edit"] = (
            hint,
            _object(
                path={"type": "string"},
                fields={"type": "object", "minProperties": 1},
                changes={"type": "array", "minItems": 1, "items": _CHANGE},
                **({"item_id": _TEXT, "remove_id": _TEXT} if indexed else {}),
                **options,
            ),
        )
    sharing = role.get("shared_notes", [])
    note_id = {"type": "string", "pattern": shared_notes.ID_PATTERN}
    if allowed("shared_read", "read" in sharing):
        tools["shared_read"] = (
            "列出临时文件或按 note_id 读取。",
            _object(note_id=note_id, **_PAGE),
        )
    if allowed("shared_write", "write" in sharing):
        tools["shared_write"] = (
            "新建共享临时文件并返回 note_id。",
            {
                **_object(
                    name={**_TEXT, "maxLength": shared_notes.MAX_NAME},
                    text={**_TEXT, "maxLength": shared_notes.MAX_CHARS},
                ),
                "required": ["name", "text"],
            },
        )
    if role.get("contacts"):
        tools["send"] = (
            "发送不超过 4000 字符的消息并结束本回合。",
            {
                **_object(
                    to={"type": "string", "enum": role["contacts"]},
                    message={"type": "string", "minLength": 2},
                ),
                "required": ["to", "message"],
            },
        )
    if actor == spec["delivery"]["by"]:
        tools["deliver"] = (
            "提交已核对的主稿。复核后改稿可再送审，若直接提交则说明 unreviewed_reason。",
            _object(unreviewed_reason=_MESSAGE),
        )
    return {
        k: {"name": k, "description": desc, "inputSchema": schema}
        for k, (desc, schema) in tools.items()
        if k == "read" or allowed(k)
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
        preparing: bool = False,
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
        schema = self.spec["schema"]
        rule = schema.get("properties", {}).get("type")
        contract = rule.get("const") if isinstance(rule, dict) else None
        used = records if records is not None else {}
        exported = mapping_export if mapping_export is not None else {}
        model = contract == "model@1"
        if model:
            from . import model_contract

            if preparing or draft_row:
                schema = model_contract.draft_schema(schema)
            contract = "mapping@4"
        # Historical contracts have dedicated evidence formats. A custom output
        # cannot bypass receipt checks by setting its own editable type field.
        if contract not in ("foreground@4", "foreground@5", "mapping@3", "mapping@4"):
            errors = output_evidence.collect(
                self.project,
                self.spec.get("run_id"),
                data,
                metadata,
                used,
                exported,
                strict=schema.get("x-lca-evidence", False),
            )
            if errors:
                return errors
            metadata = {**metadata, "systems": exported.get("systems", {})}
        errors = validate(data, schema, metadata)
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
        if errors or contract not in (
            "mapping@3",
            "mapping@4",
            "foreground@4",
            "foreground@5",
        ):
            return errors
        from .cell_evidence import check_calculation_inputs, check_cells

        original = data
        if model:
            data = model_contract.mapping_view(original)
        if contract != "foreground@4":
            errors = check_cells(self.project, original, metadata)
            if errors:
                return errors
        if contract in ("mapping@3", "mapping@4"):
            errors = mapping_receipts.collect(
                self.project,
                self.spec["run_id"],
                data,
                metadata,
                used,
                exported,
            )
        else:
            folder = calculations.directory(self.project, self.spec["run_id"])
            errors = calculations.collect(folder, data, used)
        if not errors and contract in ("mapping@4", "foreground@5"):
            errors = check_calculation_inputs(
                self.project, metadata, used, foreground=contract == "foreground@5"
            )
        if model and not errors and not (preparing or draft_row):
            errors = model_contract.verify(self, original, exported)
        return errors

    @staticmethod
    def denied() -> dict:
        return {"ok": False, "code": "permission_denied", "error": "当前角色无权限。"}

    def call(self, name: str, /, **args) -> dict:
        if self.submission.exists() or (self.turn / "closed").exists():
            return {"ok": False, "error": "当前回合已结束。"}
        try:
            if name not in self.tools:
                return self.denied()
            if (
                name == "map_record"
                and "choice" in args
                and "choice" not in self.tools[name]["inputSchema"]["properties"]
            ):
                return self.denied()
            if name == "edit":
                special = {
                    "system_result",
                    "factor_analysis",
                    "process",
                    "transfer",
                    "items",
                } & args.keys()
                if not special <= self.tools[name]["inputSchema"]["properties"].keys():
                    return self.denied()
                # An empty pointer denotes the root and carries no target. Never
                # drop a non-empty pointer or hide a conflicting operation.
                standalone = special | (args.keys() & {"changes", "remove_id"})
                if standalone and args.get("path") == "":
                    del args["path"]
                if len(standalone) > 1:
                    raise mapping_actions.InvalidArguments(
                        "一次只传 " + " 或 ".join(sorted(standalone)) + "。"
                    )
                if (
                    standalone
                    and len(args) != 1
                    and set(args) != {"item_id", "changes"}
                ):
                    option = next(iter(standalone))
                    raise mapping_actions.InvalidArguments(
                        f"只传 {option}，去掉其他参数。"
                    )
            if name == "read":
                grants = self.spec["agents"][self.actor].get("controls")
                required = {_READ_TARGETS[k] for k in args if k in _READ_TARGETS} or {
                    "read"
                }
                if grants is not None and not required.issubset(grants):
                    return self.denied()
            error = next(
                Draft202012Validator(self.tools[name]["inputSchema"]).iter_errors(args),
                None,
            )
            if error:
                if name == "send" and error.validator == "enum":
                    return self.denied()
                if name == "read" and error.validator == "enum":
                    raise ValueError(
                        f"{error.json_path} 未绑定，可选 {error.validator_value[:12]}。"
                    )
                if name == "read" and error.validator == "additionalProperties":
                    raise ValueError("read 参数未绑定，请按本轮工具定义选择读取目标。")
                hint = "参数不符合工具定义。"
                if (name == "edit" and special) or self.spec["agents"][self.actor].get(
                    "grouped"
                ):
                    if error.validator == "required":
                        fields = [
                            k for k in error.validator_value if k not in error.instance
                        ]
                        hint = "请补填 " + "、".join(fields[:5]) + "。"
                    elif error.validator == "additionalProperties":
                        extra = sorted(
                            error.instance.keys()
                            - error.schema.get("properties", {}).keys()
                        )
                        hint = (
                            "请删去未定义字段 "
                            + "、".join(str(k)[:40] for k in extra[:3])
                            + "。"
                        )
                    elif error.validator == "oneOf":
                        hint = "请按工具定义只选择一种目标或扰动方式。"
                    elif error.validator == "enum":
                        hint = f"请选择 {error.validator_value[:8]}。"
                    elif error.validator == "type":
                        hint = f"请传 {error.validator_value}。"
                result = {
                    "ok": False,
                    "code": "invalid_arguments",
                    "error": f"{error.json_path} {hint}",
                }
            else:
                result = self._invoke(name, args)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            result = {"ok": False, "error": str(exc)[:750]}
            if isinstance(exc, mapping_actions.InvalidArguments):
                result["code"] = "invalid_arguments"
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
        if "source" in args and args["source"] == self.spec["key"]:
            grants = self.spec["agents"][self.actor].get("controls")
            aliases = [
                v for s in source_catalog(self.spec) for v in (s["alias"], s["id"])
            ]
            if _named_draft(self.spec, grants, aliases):
                if set(args) & {"input", "calculation_id", "provider_receipt_id"}:
                    raise ValueError("主稿与输入、回执请分开读。")
                args = {k: v for k, v in args.items() if k != "source"}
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
                raise ValueError(
                    "资料读取只接受 source、offset、limit。请去掉 index 和 item_ids。"
                )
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

            result = read_source(
                source, args.get("offset", 0), args.get("limit", 16000)
            )
            if (
                "build_model" in self.tools
                and (self.revision is None or self.implicit_read)
                and fits({**result, "next": _READ_DRAFT})
            ):
                result["next"] = _READ_DRAFT
            return result
        if "input" in args:
            if args["input"] not in self.spec["inputs"]:
                raise ValueError("只读输入无需 revision，请使用本轮已绑定的输入名。")
            result = document(self.spec["inputs"][args["input"]], args)
            if args["input"] == "inventory" and args.get("index"):
                ids = self.spec["metadata"].get("mapping_ids")
                if ids is not None and fits({**result, "mapping_ids": ids}):
                    result["mapping_ids"] = ids
            return result
        current = self.project.read(self.spec["key"])
        revision = current["revision"]
        if "revision" in args and args["revision"] != revision:
            raise ValueError("修订已变更，请重新读取主稿。")
        result = document(
            current["data"], args, revision=revision, schema=self.spec["schema"]
        )
        if (
            "build_model" in self.tools
            and result.get("has_more")
            and args.get("limit", 16000) < 100
        ):
            cue = "limit 按字符计。读主稿请传 {}，长稿按 next_offset 续读。"
            if fits({**result, "next": cue}):
                result["next"] = cue
        self.revision = revision
        self.implicit_read = False
        return result

    def _invoke(self, name: str, args: dict) -> dict:
        key, owner = self.spec["key"], self.spec["owner"]
        if name == "shared_write":
            return shared_notes.write(self.project, self.spec, self.actor, **args)
        if name == "shared_read":
            return shared_notes.read(self.project, self.spec, **args)
        if name == "read":
            return self._read(args)
        if self.implicit_read and name in {"edit", "review", "deliver"}:
            raise ValueError("前序操作由工具自动读取。" + _READ_DRAFT)
        if name == "inspect_schema":
            schema = self.spec["schema"]
            if "field" in args:
                if "values" in args:
                    raise ValueError("试填用 path 和 values，请去掉 field。")
                info = schema_fields.lookup(
                    schema, key, args["field"], args.get("path")
                )
                return document(info, args, field="schema")
            if "path" in args:
                path = schema_fields.inspect_pointer(schema, key, args["path"])
                if "build_model" in self.tools:
                    from .model_edit import inspect_path

                    path, guide = inspect_path(self.spec, {**args, "path": path})
                    if guide:
                        if self.spec["agents"][self.actor].get("grouped"):
                            guide["hint"] = tool_groups.hint(guide["hint"])
                        return document(guide, args, field="schema")
                current = self.project.read(key)
                try:
                    info = schema_fields.preview(
                        schema, current["data"], path, args.get("values")
                    )
                except ValueError:
                    if "values" in args or not path:
                        raise
                    # Scalars, lists of scalars and deeper fields may have no
                    # object in the draft. Show definitions, never pick a row.
                    info = schema_fields.definition_at(schema, path)
                if "readOnly" in info:
                    info["writable"] = "edit" in self.tools and not info["readOnly"]
                return document(
                    info, args, field="schema", revision=current["revision"]
                )
            if "values" in args:
                raise ValueError("试填 values 需要对象 path。")
            return document(schema, args, field="schema")
        if name == "validate":
            details = {}
            current = self.project.read(key)
            errors = self.validate(current["data"], mapping_export=details)
            result = {"ok": True, "valid": not errors, "errors": errors}
            if errors and {"read", "edit"} <= self.tools.keys():
                result.update(
                    schema_fields.repair_hint(
                        self.spec["schema"], current["data"], errors[0]
                    )
                )
            if errors and "build_model" in self.tools:
                doc = current["data"]
                if self.revision is None or self.implicit_read:
                    result["next"] = _READ_DRAFT
                elif not doc.get("processes"):
                    result["next"] = (
                        "先核对工序和本批产出。文本用 edit(process=...)，外购另用 map_record。"
                    )
                elif doc.get("coverage") == "complete" and not doc.get(
                    "product_system"
                ):
                    result["next"] = (
                        "完整交付需要工具回执。核对工序和用量后调用 build_model，不要手填求解结果。"
                    )
            if "deliver" in self.tools:
                reviews = self.project.reviews(owner)
                if reviews and reviews[-1]["revision"] != current["revision"]:
                    result["review_warning"] = REVIEW_WARNING
            if details.get("mapping_warnings"):
                result["mapping_warnings"] = details["mapping_warnings"]
            return result
        if name == "build_model":
            from .model_build import execute

            return execute(self)
        if name in mapping_actions.OPERATIONS:
            return mapping_actions.write(self, name, args)
        if name == "edit":
            if self.revision is None:
                raise ValueError(_READ_DRAFT)
            if set(args) == {"factor_analysis"}:
                from . import factor_edit

                return factor_edit.write(self, args["factor_analysis"])
            if set(args) == {"system_result"}:
                from . import solver_edit

                return solver_edit.write(self, args["system_result"])
            if set(args) == {"items"}:
                from . import foreground_edit

                patch = foreground_edit.plan(self, args["items"])
                if not patch:
                    return {"ok": True, "revision": self.revision}
            elif set(args) in ({"process"}, {"transfer"}):
                from . import model_edit

                patch = model_edit.plan(self, args)
            else:
                schema = self.spec["schema"]
                doc = self.project.read(key)["data"]
                if (
                    "fields" in args
                    and "build_model" in self.tools
                    and "item_id" not in args
                ):
                    from .model_edit import check_fields

                    check_fields(self, args.get("path", ""), args["fields"])
                patch = schema_fields.plan_edit(schema, doc, args)
            rule = self.spec["schema"].get("properties", {}).get("type")
            role = self.spec["agents"][self.actor]
            if (
                isinstance(rule, dict)
                and rule.get("const") == "foreground@5"
                and {"read", "read_receipt", "edit"} <= set(role.get("controls") or ())
            ):
                from .foreground_edit import expand

                patch = expand(self.project, self.spec["run_id"], patch)
            updated = self.project.edit(
                key,
                owner,
                self.revision,
                patch,
                self.actor,
                edit_schema=self.spec["schema"]
                if role.get("grouped") or {"item_id", "remove_id"} & args.keys()
                else None,
                item_id=args.get("item_id"),
                remove_id=args.get("remove_id"),
            )
            self.revision = updated["revision"]
            return {"ok": True, "revision": self.revision}
        if name in ("send", "pause", "review"):
            field = {"send": "message", "pause": "reason", "review": "note"}[name]
            # Check here instead of SDK pre-validation, which would echo the text.
            if name == "send" and len(args[field]) > 4000:
                raise ValueError(
                    "消息超过 4000 字符，请将正文写入临时文件，send 只发文件编号。"
                )
            if sum(c.isalnum() for c in args[field]) < 2:
                raise ValueError("说明过短或只有符号。")
        if name == "review":
            if self.revision is None:
                raise ValueError("请先读取本次复核的主稿。")
            if len(encode(args).encode()) > 14000:
                raise ValueError("复核范围过大，请分批登记或针对整稿。")
            record = self.project.review(
                key,
                owner,
                self.revision,
                self.actor,
                schema=self.spec["schema"],
                **args,
            )
            return {"ok": True, "review": record}
        action: dict[str, Any] = {"actor": self.actor, "tool": name}
        # Cross-turn reuse is limited to the same submitter, not edit/review
        # authority. Project.deliver rechecks the owner and revision under lock.
        revision = self.revision
        if revision is None:
            revision = self.spec.get("delivery_revision")
        if name == "deliver":
            if revision is None:
                raise ValueError(_READ_DRAFT)
            records = {}
            mapping_export = {}
            receipt = self.project.deliver(
                key,
                owner,
                revision,
                lambda data: self.validate(data, records, mapping_export),
                unreviewed_reason=args.get("unreviewed_reason"),
                schema=self.spec["schema"],
                mapping_export=mapping_export,
                calculations=records,
                checkpoint=self.spec["checkpoint"],
                metadata={**self.spec["metadata"], "agent": self.actor},
            )
            if not receipt["accepted"]:
                return {"ok": False, "accepted": False, "errors": receipt["errors"]}
            # The formal archive can contain a reviewer's auxiliary work.
            # Delivering a document does not grant access to those receipts.
            action["receipt"] = {
                k: v
                for k, v in receipt.items()
                if k not in ("supporting_calculations", "unresolved_calculations")
            }
        elif name in {"send", "pause"}:
            action.update(args)
            if (
                name == "send"
                and "deliver" in self.tools
                and not self.implicit_read
                and revision is not None
            ):
                action["delivery_revision"] = revision
        else:
            raise ValueError("不支持的操作。")
        # Pi observes this path, even before returning from a tool call. Publish last.
        atomic_json(self.submission, action)
        if name in {"send", "pause"}:
            return {"ok": True, "accepted": True}
        return {"ok": True, "accepted": True, **action}


async def serve(control: Control) -> None:
    import mcp.types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    server = Server("harness_control")

    role = control.spec["agents"][control.actor]
    grouped = role.get("grouped")
    offered = (
        tool_groups.offered_controls(role, control.tools) if grouped else control.tools
    )

    async def list_tools(_req, _params):
        return types.ListToolsResult(tools=[types.Tool(**d) for d in offered.values()])

    async def call_tool(_req, params):
        args = params.arguments or {}
        if params.name not in offered or (
            grouped and params.name == "read" and "source" in args
        ):
            result = control.denied()
        else:
            result = control.call(params.name, **args)
            if grouped and result.get("code") != "permission_denied":
                result = tool_groups.feedback(params.name, result)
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
