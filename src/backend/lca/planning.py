"""Bind selected evidence or a read-only inventory to one output-producing node."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from backend.core.agents.assignment_models import load_default_model

from . import annotations
from .control import descriptors
from .definitions import Catalog, Node, load_schema, validate
from .storage import Project, load_json, safe_id


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workflow: str
    mode: Literal["new", "revise"] = "new"
    input_kind: Literal["external", "sources", "standard"] = "sources"
    source_ids: list[str] = []
    all_sources: bool = False
    base: str | None = None
    inventory: str | None = None
    fields: dict[str, str] = {}
    notes: str = ""
    models: dict[str, str] = {}
    prompts: dict[str, str] = {}
    token: str = ""


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def source_for(p: Project, sid: str) -> dict:
    folder = p.path / "sources" / safe_id(sid)
    raw = folder / "raw"
    if any(x.resolve() != x for x in [raw, folder / "info.json"]):
        raise ValueError("资料路径无效")
    info = load_json(folder / "info.json")
    with raw.open("rb") as f:
        if (
            info["id"] != sid
            or hashlib.file_digest(f, "sha256").hexdigest() != info["sha256"]
        ):
            raise ValueError(f"资料已变化，请重新上传 {sid}")
    return {**info, "path": str(raw)}


_OLD_FOREGROUND = {
    "foreground@1": "foreground.json",
    "foreground@2": "foreground-v2.json",
    "foreground@3": "foreground-v3.json",
    "foreground@4": "foreground-v4.json",
}


def _assignment(
    root: Path, node: Node, plan: Plan, legacy: str = "", *, schema=None, sources=()
) -> dict:
    result = node.snapshot()
    common = result.pop("common_prompt")
    if plan.input_kind != "standard":
        result["inputs"] = {}
    context = {**result, "schema": schema or {}, "sources": sources}
    for name, role in result["agents"].items():
        enabled = descriptors(context, name)
        actions = list(enabled)
        reads = enabled.get("read", {}).get("inputSchema", {}).get("properties", {})
        targets = []
        if "revision" in reads:
            targets.append("draft")
        targets.extend(k for k in ("source", "input") if k in reads)
        if "provider_receipt_id" in reads:
            targets.append("receipt")
        prompt = [
            common,
            f"岗位 {name}（{node.title}）。{role['task']}",
            "本次工具：" + ", ".join(actions + role["tools"]),
        ]
        if role["contacts"]:
            prompt.append("可联系：" + ", ".join(role["contacts"]))
        if legacy and node.output == "foreground":
            prompt.append(
                f"本稿由旧版 {legacy} 载入。回查原件，拆分旧 raw 与修正，补齐新字段。"
            )
        if "input" in reads:
            if legacy:
                prompt.append(f"只读清单为旧版 {legacy}。先核对计量基准、速率和边界。")
            prompt.append(
                "read(input='inventory',index=true) 查行号。按 mapping_ids 和 map_as 取交付行，保留原量。"
            )
        if "provider_receipt_id" in reads:
            prompt.append(
                "长回执用 read(provider_receipt_id=编号) 或 read(calculation_id=编号) 分页。"
            )
        if "map_record" in actions:
            prompt.append(
                "map_record 记录来源，默认 pending。"
                + (
                    "复用清单给 inventory_id，默认沿用原 ID。"
                    if result["inputs"]
                    else "直读给 id、flow 和 observations。每项用 source 配 cell 或 line/quote，数值须有单位，文本另给 value。未知目标量给观察命名 field。推算量传 calculation_id。"
                )
            )
        if "map_candidates" in actions:
            prompt.append("只补备选用 map_candidates，未建行可先传回执编号。")
        if "map_select" in actions:
            prompt.append(
                "map_select 选定供方时自动登记候选。reason 说明口径与边界。basis_quote 和 scope_quote 用原文或 @字段名，兼容单位自动换算，口径不同另给 conversion_id。"
            )
        if "map_summary" in actions:
            prompt.append(
                "map_summary 汇总缺口与库状态，库身份须另核。无数据传 no_data=true、evidence 和 gaps。"
            )
        if "calculation.evaluate" in role["tools"]:
            if node.output == "mapping":
                prompt.append(
                    "折算用 calculation.evaluate(expression,unit,inputs)，输入列 name、quantity、unit、ref 或已绑定 item_id。禁止裸数字算式。"
                )
            else:
                prompt.append(
                    "计算用 expression、unit。具名变量用 values 或含来源的 inputs。连续计算用 {name,calculation_id}。"
                )
        if "calculation.convert" in role["tools"]:
            prompt.append(
                "同量纲换算用 calculation.convert(quantity,from_unit,to_unit)，中间结果可传 calculation_id 和 to_unit。"
            )
        if (
            node.output == "foreground"
            and "edit" in actions
            and "calculation.evaluate" in role["tools"]
        ):
            prompt.append(
                "跨行计算在 inputs 只传 {name,item_id}，工具读取采用量并绑定依据。"
            )
        if "review" in actions:
            prompt.append(
                "用 review(verdict,note,item_ids?) 记录复核依据，结论选 checked、disputed 或 uncertain，绑定所读版本。"
            )
        if "deliver" in actions:
            prompt.append(
                "核对当前稿后自主决定何时调用 deliver()，收到成功回执才算完成。"
            )
        if "pause" in actions:
            prompt.append("确实需要研究者介入时用 pause(reason)。")
        prompt.append(
            "本轮计划："
            + json.dumps(
                {"mode": plan.mode, "fields": plan.fields, "notes": plan.notes},
                ensure_ascii=False,
            )
        )
        key = node.id + "." + name
        guidance = plan.prompts.get(key) or plan.prompts.get(name)
        if guidance:
            prompt.append("本次岗位补充：" + guidance)
        role.update(
            prompt="\n".join(prompt),
            actions=actions,
            read_targets=targets,
            model=plan.models.get(key)
            or plan.models.get(name)
            or role["model"]
            or load_default_model(root),
        )
    if not any(
        {"edit", "map_record", "map_item"}.intersection(role["actions"])
        for role in result["agents"].values()
    ):
        raise ValueError(
            "当前输入方式下没有可写主稿的工具，请核对 edit 或 map_record 及其读取范围。"
        )
    return result


def resolve(root: Path, p: Project, plan: Plan) -> dict:
    cat = Catalog(root)
    if plan.workflow not in cat.plans:
        raise ValueError("节点未注册")
    flow = cat.plans[plan.workflow]
    target = cat.nodes[flow.target]
    output = target.output
    if set(plan.fields) - {f.id for f in flow.fields}:
        raise ValueError("计划含其他节点的字段，请刷新预览")
    for field in flow.fields:
        value = plan.fields.get(field.id, "")
        if field.options and value and value not in field.options:
            raise ValueError(f"{field.label} 取值无效。")
        if field.required and not value.strip():
            raise ValueError("请填写" + field.label)
    if plan.base and plan.mode != "revise":
        raise ValueError("新建任务不能覆盖指定的历史版本")
    if plan.mode == "revise" and not plan.base:
        raise ValueError("请明确指定要修订的版本")
    if plan.input_kind == "external":
        # The old API spelling now means direct evidence, including multi-file input.
        plan = plan.model_copy(update={"input_kind": "sources"})
    if plan.inventory and not (target.inputs and plan.input_kind == "standard"):
        raise ValueError("请使用与清单来源相符的版本")
    source_ids = list(dict.fromkeys(plan.source_ids))
    if plan.all_sources:
        source_ids = list(
            dict.fromkeys(source_ids + [s["id"] for s in annotations.uploaded(p)])
        )
        plan = plan.model_copy(update={"source_ids": source_ids})
    sources = [source_for(p, s) for s in source_ids]
    if any(annotations.is_generated(s) for s in sources):
        raise ValueError("用户注释文档由系统自动提供，不能作为输入资料或主清单")
    baseline = p.version(output, plan.base) if plan.base else None
    legacy = ""
    if output == "foreground" and baseline and baseline.get("type") in _OLD_FOREGROUND:
        legacy = baseline["type"]
    inherited = []
    if plan.base:
        inherited = next(h for h in p.history(output) if h["version"] == plan.base)[
            "metadata"
        ].get("source_ids", [])
    inventory = None
    standard = None
    if plan.input_kind == "standard":
        if target.inputs and plan.inventory:
            inventory = p.version("foreground", plan.inventory)
        elif target.inputs or not plan.base:
            if not sources:
                raise ValueError("请选择标准清单版本或标准 JSON")
            try:
                standard = load_json(Path(sources[0]["path"]))
            except (ValueError, UnicodeError) as exc:
                raise ValueError(
                    "所选主文件不是有效的标准 JSON，可改选“直接使用资料”"
                ) from exc
            if not isinstance(standard, dict):
                raise ValueError("标准清单须是 JSON 对象，可改选“直接使用资料”")
            if target.inputs:
                inventory = standard
            else:
                baseline = standard
        if standard is not None or inventory is not None:
            kind = target.inputs.get("inventory", output)
            data = inventory if target.inputs else baseline
            input_schema = cat.schemas[kind]
            if (
                kind == "foreground"
                and isinstance(data, dict)
                and isinstance(data.get("type"), str)
                and data["type"] in _OLD_FOREGROUND
            ):
                # The retired contract is input-only, never advertised for new deliveries.
                legacy = data["type"]
                input_schema = load_schema(
                    root / "harness/schemas/legacy" / _OLD_FOREGROUND[legacy]
                )
            errors = validate(data, input_schema)
            if errors:
                raise ValueError(
                    f"标准输入不符合 {kind}，请核对主文件或改选“直接使用资料”。{errors[0]}"
                )
            # Preserve foreign provenance. The file actually supplied is the
            # only locally verifiable source of each imported assertion.
            if standard and kind in ("foreground", "mapping"):
                for index, item in enumerate(standard["data"]["items"]):
                    for k, trace in enumerate(item["trace"]):
                        if trace["origin"] == "source":
                            trace["imported_ref"] = trace["ref"]
                            trace["ref"] = (
                                sources[0]["id"] + f"#/data/items/{index}/trace/{k}"
                            )
                            trace["review"] = "pending"
                        elif trace.get("review") == "verified":
                            trace["review"] = "pending"
    elif not (sources or baseline or plan.notes.strip()):
        raise ValueError("请提供资料或研究说明")
    if baseline and output in ("foreground", "mapping"):
        # Only the new draft changes. Preserve identifiers and evidence, never
        # infer reference quantities or sign a new revision on an agent's behalf.
        if legacy and output == "foreground":
            baseline["type"] = cat.schemas["foreground"]["properties"]["type"]["const"]
        if output == "mapping" and baseline.get("type") in (
            "mapping@1",
            "mapping@2",
            "mapping@3",
        ):
            # Keep the original historical version immutable. Missing information
            # in a new draft must be checked against its source, never guessed.
            baseline["type"] = cat.schemas["mapping"]["properties"]["type"]["const"]
        for item in baseline["data"]["items"]:
            for trace in item["trace"]:
                if trace.get("review") == "verified":
                    trace["review"] = "pending"
    nodes = [
        _assignment(
            root, target, plan, legacy, schema=cat.schemas[output], sources=sources
        )
    ]
    annotation_doc = annotations.build(sources)
    if annotation_doc:
        annotations.apply_prompts(nodes, annotation_doc)
    schemas = {output: cat.schemas[output]}
    result = {
        "project_id": p.path.name,
        "workflow": flow.id,
        "output": output,
        "nodes": nodes,
        "plan": plan.model_dump(
            exclude={"token"} if plan.all_sources else {"token", "all_sources"}
        ),
        "sources": sources,
        "inherited": inherited,
        "schemas": schemas,
        "baseline": baseline,
        "inventory": inventory,
    }
    if annotation_doc:
        result["annotations"] = annotation_doc
    result["token"] = digest(result)
    return result


def preview(task: dict):
    return {k: task[k] for k in ("token", "workflow", "output", "nodes")}
