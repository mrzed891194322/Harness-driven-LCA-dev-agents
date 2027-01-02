"""Bind the user's selected files to one output-producing node."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core.agents.assignment_models import load_default_model

from . import annotations, revision, tool_groups
from .control import descriptors
from .definitions import Catalog, Node, expert_prompt, format_contacts
from .storage import Project, load_json, safe_id


class ItemRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    item_id: str = Field(min_length=1)
    request: str = ""
    evidence_id: str | None = Field(default=None, min_length=1)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workflow: str
    mode: Literal["new", "revise"] = "new"
    base: str = ""
    revisions: list[ItemRevision] = []
    source_ids: list[str] = []
    all_sources: bool = False
    fields: dict[str, str] = {}
    notes: str = ""
    models: dict[str, str] = {}
    prompts: dict[str, str] = {}
    contacts: dict[str, dict[str, str]] = Field(default_factory=dict)
    expert: str = ""
    token: str = ""

    @model_validator(mode="before")
    @classmethod
    def uploaded_files_only(cls, value):
        if not isinstance(value, dict):
            return value
        data = dict(value)
        # Accept the old upload-only spelling without publishing it as a choice.
        if data.pop("input_kind", "sources") not in ("sources", "external") or data.pop(
            "inventory", None
        ) not in (None, ""):
            raise ValueError("不支持绑定清单或历史版本。请自行选择并上传原始文件。")
        mode = data.get("mode", "new")
        base = data.get("base") or ""
        if mode == "new" and (base or data.get("revisions")):
            raise ValueError(
                "普通新建不能绑定父版或条目意见。请改用修订，或去掉这些字段。"
            )
        if mode == "revise" and not str(base).strip():
            raise ValueError("修订须选定父版。请保留原版本，另行选择资料新建任务。")
        if mode not in ("new", "revise"):
            raise ValueError("任务模式无效。")
        data["base"] = str(base).strip()
        return data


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


def _apply_contact_notes(agents: dict, overrides: dict[str, dict[str, str]]) -> None:
    """Replace text on existing edges of this snapshot only, preserving their order."""
    for sender, notes in overrides.items():
        if sender not in agents:
            raise ValueError(f"本节点没有岗位 {sender}，请核对协作约定。")
        current = agents[sender]["contacts"]
        for target in notes:
            if target not in current:
                raise ValueError(f"{target} 不是 {sender} 的联系人，不能设置协作约定。")
        changes = {name: note.strip() for name, note in notes.items() if note.strip()}
        if changes:
            defaults = current if isinstance(current, dict) else dict.fromkeys(current, "")
            agents[sender]["contacts"] = {**defaults, **changes}


def _assignment(root: Path, node: Node, plan: Plan, *, schema=None, sources=()) -> dict:
    result = node.snapshot()
    _apply_contact_notes(result["agents"], plan.contacts)
    result.pop("inputs", None)
    common = result.pop("common_prompt")
    # Resolve once for the entire node. Each Pi session (including handoffs)
    # receives the same frozen method in its role system prompt.
    if plan.expert:
        if plan.expert not in node.experts:
            raise ValueError("所选专家提示词不适用于当前节点，请刷新预览")
        method = expert_prompt(root, plan.expert)
        result["expert"] = {
            "id": plan.expert,
            "sha256": hashlib.sha256(method.encode()).hexdigest(),
        }
        expert_section = f"专家方法（{plan.expert}）\n{method}"
    plan_view = {"mode": plan.mode, "fields": plan.fields, "notes": plan.notes}
    if plan.mode == "revise":
        plan_view["base"] = plan.base
    context = {**result, "schema": schema or {}, "sources": sources, "key": node.output}
    for name, role in result["agents"].items():
        enabled = descriptors(context, name)
        actions = list(enabled)
        reads = enabled.get("read", {}).get("inputSchema", {}).get("properties", {})
        targets = []
        if "revision" in reads:
            targets.append("draft")
        if "source" in reads:
            targets.append("source")
        if "provider_receipt_id" in reads:
            targets.append("receipt")
        if role.get("grouped"):
            role["operations"] = list(tool_groups.routes(role, enabled).values())
        prompt = [
            tool_groups.hint(common) if role.get("grouped") else common,
            "本轮计划：" + json.dumps(plan_view, ensure_ascii=False),
            f"岗位 {name}（{node.title}）。{role['task']}",
        ]
        if plan.expert:
            prompt.append(expert_section)
        edits = enabled.get("edit", {}).get("inputSchema", {}).get("properties", {})
        if not role.get("grouped"):
            prompt.append("本次工具：" + ", ".join(actions + role["tools"]))
            if role["contacts"]:
                prompt.append(format_contacts(role["contacts"]))
            if "check_next" in actions:
                exits = "、".join(
                    k + "()" for k in ("send", "deliver", "pause") if k in actions
                )
                prompt.append(
                    f"本回合调用 {exits} 前先调用 check_next()，之后改稿需重查。"
                )
            if "provider_receipt_id" in reads:
                prompt.append(
                    "长回执用 read(provider_receipt_id=编号) 或 read(calculation_id=编号) 分页。"
                )
            if "factor_analysis" in edits:
                prompt.append(
                    "已有活动量和直接因子时，先 read()，再一次 edit(factor_analysis={unit,method,items,excluded,scenarios})。"
                    "items 每项给 id、activity、unit、activity_ref、factor、factor_unit、factor_ref。"
                    "excluded 缺项逐条给 id、reason、ref，无缺项传 []。引用可用 S1#L2。"
                    "情景给 id、changed_id、changed_field（factor 或 activity）、ref，另给 after 或 change_pct（如 -10）。"
                    "工具自动计算贡献、基准、小计和情景，保留计划及依据。"
                )
            if "system_result" in edits:
                hint = (
                    "已实际求解时先 read()，再 edit(system_result={system_receipt_id,targets,coverage,upstream,evidence})。"
                    "targets 数组用 {impact_id} 或 {flow_id,direction,location_id}。"
                    "upstream 是资料定位数组，evidence 是说明数组，partial 要另给 gaps。"
                )
                if "factor_analysis" in edits:
                    hint += (
                        "分析只选一项目标，另给 conclusions、limitations 两个文字数组。"
                        "有参数重算时给 parameter_unit 和 held_fixed，自动填写占比与变化量。"
                    )
                else:
                    hint += "清单另给 provenance 说明模型来源与边界。"
                prompt.append(hint)
            if edits.keys() & {"system_result", "factor_analysis"}:
                prompt.append(
                    "采用快捷写入时，不必手抄计算回执、计划或结果索引。"
                    "已有结果时先核对，确认整组替换才在参数内传 replace=true。写入后 read()、validate() 核实再交卷。"
                )
            if "map_record" in actions:
                prompt.append(
                    "map_record 记录来源，默认 pending。给 id、flow 和 observations。每项用 source 配 cell 或 line/quote，数值须有单位，文本另给 value。未知目标量给观察命名 field。推算量传 calculation_id。"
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
                if "map_record" in actions:
                    prompt.append(
                        "折算用 calculation.evaluate(expression,unit,inputs)，输入列 name、quantity、unit、ref 或已绑定 item_id。禁止裸数字算式。"
                    )
                else:
                    prompt.append(
                        "计算用 expression、unit。具名变量用 values 或含来源的 inputs。连续计算用 {name,calculation_id}。quantity 保留计算值，rounded_quantity 仅供显示。"
                    )
            if "calculation.convert" in role["tools"]:
                prompt.append(
                    "同量纲换算用 calculation.convert(quantity,from_unit,to_unit)，中间结果可传 calculation_id 和 to_unit。"
                )
            if (
                context["schema"].get("x-lca-row-calculation")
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
                    "deliver() 收到成功回执才算交付完成。"
                )
            if "pause" in actions:
                prompt.append("仅在需要研究者介入时用 pause(reason)；资料缺口记入 gaps，正常交卷即可。")
        else:
            if "help" in actions:
                prompt.append(
                    "不熟悉操作或反复出错时可用 workflow.help(tool=组名) 查目录，加 topic 读示例。"
                )
            if role["contacts"]:
                prompt.append(format_contacts(role["contacts"], grouped=True))
            if "check_next" in actions:
                exits = "、".join(
                    "workflow." + k for k in ("send", "deliver", "pause") if k in actions
                )
                prompt.append(
                    f"本回合调用 {exits} 前先调用 workflow.check_next，之后改稿需重查。"
                )
            if "deliver" in actions:
                prompt.append(
                    "workflow.deliver 成功才算交付。"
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
        {
            "edit",
            "map_record",
            "map_item",
            "set_summary",
            "add_flows",
            "declare_no_data",
        }.intersection(role["actions"])
        for role in result["agents"].values()
    ):
        raise ValueError("没有可写主稿的工具，请核对 edit 或 map_record 及其读取范围。")
    return result


def resolve(root: Path, p: Project, plan: Plan) -> dict:
    cat = Catalog(root)
    if plan.workflow not in cat.plans:
        raise ValueError("节点未注册")
    flow = cat.plans[plan.workflow]
    target = cat.nodes[flow.target]
    output = target.output
    parent = None
    previous_sources = {}
    if plan.mode == "revise":
        if output not in revision.REVISABLE:
            raise ValueError("当前仅开放前景清单和建模的修订。")
        parent = revision.parent_manifest(p, output, plan.base)
        schema = cat.schemas[output]
        expected = schema.get("properties", {}).get("type", {}).get("const")
        if expected and parent["data"].get("type") != expected:
            raise ValueError("父版结构与当前节点不一致，不能直接修订。")
        metadata = parent["manifest"].get("metadata", {})
        previous_sources = {
            item["id"]: item["sha256"] for item in metadata.get("sources", [])
        }
        old_fields = metadata.get("plan_fields", {})
        fields = {f.id: old_fields[f.id] for f in flow.fields if f.id in old_fields}
        updates: dict = {"fields": {**fields, **plan.fields}}
        if "source_ids" not in plan.model_fields_set:
            updates["source_ids"] = list(previous_sources)
        plan = plan.model_copy(update=updates)
    if set(plan.fields) - {f.id for f in flow.fields}:
        raise ValueError("计划含其他节点的字段，请刷新预览")
    for field in flow.fields:
        value = plan.fields.get(field.id, "")
        if field.options and value and value not in field.options:
            raise ValueError(f"{field.label} 取值无效。")
        if field.required and not value.strip():
            raise ValueError("请填写" + field.label)
    if (
        cat.schemas[output].get("properties", {}).get("type", {}).get("const")
        == "model@1"
    ):
        from uuid import UUID

        if method := plan.fields.get("impact_method_id"):
            try:
                if str(UUID(method)) != method:
                    raise ValueError
            except ValueError:
                raise ValueError("请填写实际的影响方法 UUID 或留空。") from None
    source_ids = list(dict.fromkeys(plan.source_ids))
    if plan.all_sources:
        source_ids = list(
            dict.fromkeys(
                source_ids
                + [
                    s["id"]
                    for s in annotations.uploaded(p)
                    if not revision.is_generated(s)
                ]
            )
        )
        plan = plan.model_copy(update={"source_ids": source_ids})
    if parent:
        missing = (revision.referenced_sources(parent) & previous_sources.keys()) - set(
            source_ids
        )
        if missing:
            raise ValueError("请勾选父版仍在引用的资料：" + "、".join(sorted(missing)))
    sources = []
    for sid in source_ids:
        try:
            sources.append(source_for(p, sid))
        except FileNotFoundError:
            if sid in previous_sources:
                raise ValueError(f"父版原件 {sid} 缺失，请核对项目档案。") from None
            raise
    if any(revision.generated(s) for s in sources):
        raise ValueError("系统生成的说明文档不能作为输入资料")
    revision_doc = None
    if parent:
        if any(
            s["id"] in previous_sources and s["sha256"] != previous_sources[s["id"]]
            for s in sources
        ):
            raise ValueError("父版原件已变化，不能按旧编号修订。")
        known = {
            row["item_id"]: row for row in revision.item_rows(parent["data"], schema)
        }
        seen = set()
        cleaned = []
        for item in plan.revisions:
            if item.item_id not in known:
                raise ValueError(f"父版没有条目 {item.item_id}。")
            if item.item_id in seen:
                raise ValueError(f"条目 {item.item_id} 的意见重复。")
            seen.add(item.item_id)
            if item.evidence_id:
                choices = known[item.item_id].get("choices", [])
                if output != "foreground" or item.evidence_id not in {
                    c["id"] for c in choices
                }:
                    raise ValueError(f"条目 {item.item_id} 没有这个候选来源。")
                if not item.request.strip():
                    item = item.model_copy(
                        update={"request": f"采用 {item.evidence_id}"}
                    )
            elif not item.request.strip():
                raise ValueError("请填写条目意见或点选候选来源。")
            cleaned.append(item.model_dump(exclude_none=True))
        if not (cleaned or plan.notes.strip()):
            raise ValueError("请至少点名一条修订意见，或填写整稿说明。")
        plan = plan.model_copy(
            update={"revisions": [ItemRevision(**row) for row in cleaned]}
        )
        revision_doc = revision.build(
            project_id=p.path.name,
            output=output,
            base=plan.base,
            data=parent["data"],
            schema=schema,
            revisions=cleaned,
            notes=plan.notes,
            source_ids=source_ids,
        )
    elif not (sources or plan.notes.strip()):
        raise ValueError("请提供资料或研究说明")
    nodes = [
        _assignment(root, target, plan, schema=cat.schemas[output], sources=sources)
    ]
    annotation_doc = annotations.build(sources)
    if annotation_doc:
        annotations.apply_prompts(nodes, annotation_doc)
    if revision_doc:
        revision.apply_prompts(nodes, revision_doc)
    schemas = {output: cat.schemas[output]}
    dumped = plan.model_dump(
        exclude={"token"} if plan.all_sources else {"token", "all_sources"}
    )
    if not plan.contacts:
        dumped.pop("contacts", None)
    if plan.mode != "revise":
        dumped.pop("base", None)
        dumped.pop("revisions", None)
    result = {
        "project_id": p.path.name,
        "workflow": flow.id,
        "output": output,
        "nodes": nodes,
        "plan": dumped,
        "sources": sources,
        "schemas": schemas,
    }
    if annotation_doc:
        result["annotations"] = annotation_doc
    if parent:
        result["baseline"] = plan.base
        result["parent_digest"] = parent["manifest"]["digest"]
        result["parent_draft"] = (
            revision.editable_model(parent["data"], plan.fields)
            if output == "model"
            else parent["data"]
        )
        result["revision_notes"] = revision_doc
    result["token"] = digest(result)
    return result


def preview(task: dict):
    result = {k: task[k] for k in ("token", "workflow", "output", "nodes")}
    if notes := task.get("revision_notes"):
        result["revision_notes"] = {
            k: notes[k] for k in ("id", "name", "content", "kind") if k in notes
        }
        result["parent_items"] = revision.item_rows(
            task["parent_draft"], task["schemas"][task["output"]]
        )
    return result
