"""Append foreground observations and adopt calculation receipts in one draft edit."""

from __future__ import annotations

import re
from copy import deepcopy

from jsonschema import Draft202012Validator

from . import calculations, cell_evidence, text_evidence
from .definitions import validate

# A shorthand encodes both decisions. Never infer a boundary from a flow name.
_EXCHANGES = (
    "external_input",
    "external_output",
    "internal_input",
    "internal_output",
    "emission_output",
    "waste_output",
)
# Named non-receipt tokens only. Unknown calc_* IDs stay rejected.
_CALC_PLACEHOLDERS = frozenset({"calc_unused", "calc_placeholder"})


def options(schema, *, receipts=False):
    defs = schema["$defs"]
    row = defs["row"]
    text = {"type": "string", "pattern": r"\S"}
    required = [
        k
        for k in row["required"]
        if k not in ("quantity", "state", "trace", "role", "unit", "scenario", "basis")
    ]
    # Causal order: identity, then role/hierarchy/basis, then exchange, then evidence.
    fields: dict[str, dict] = {}
    fields["id"] = text
    fields["flow"] = {
        **text,
        "description": "原件物料或参数名，勿填 external_input 等流向枚举。",
    }
    fields["process"] = {**text, "description": "原件中的工序或活动名称。"}
    fields["kind"] = {
        **text,
        "description": "类别词，如 material；参数须另填 role='parameter'，不要只写 kind。",
    }
    fields["role"] = {
        "enum": row["properties"]["role"]["enum"],
        "description": (
            "flow 独立流，total 汇总，component 分项，observation 其他基准原始流，"
            "parameter 无流向参数。"
        ),
    }
    fields["map_as"] = {"enum": row["properties"]["map_as"]["enum"]}
    fields["parent_id"] = text
    fields["scenario"] = text
    fields["basis"] = text
    fields["exchange"] = {
        "enum": [*_EXCHANGES, *row["properties"]["exchange"]["enum"]],
        "description": (
            "除 role='parameter' 外必填，选 external_input、external_output、"
            "internal_input、internal_output、emission_output 或 waste_output。"
        ),
    }
    fields["direction"] = {"enum": row["properties"]["direction"]["enum"]}
    fields["ref"] = {**text, "description": "如 S1#L3、S2#表名!A1 或 S3#Slide1#P2。"}
    fields["value"] = {"type": "number", "description": "原件数值读数，后接 unit。"}
    fields["unit"] = {
        **text,
        "description": "原件读数单位（如 kg、kWh，无量纲填 '1'）；填 value 时必填。",
    }
    fields["missing"] = {
        **text,
        "description": "仅缺量时照录原文替代 value 和 unit；有数值时省略。",
    }
    fields["reason"] = text
    fields["correction"] = {
        "type": "object",
        "description": "仅原件有另处勘误/修正值时填写；照录原值时必须省略。",
        "required": ["ref", "value", "reason", "decision"],
        "additionalProperties": False,
        "properties": {
            "ref": text,
            "value": {"type": "number"},
            # Empty reason is allowed through so a self-echo can be stripped later.
            "reason": {"type": "string"},
            "decision": defs["correction"]["properties"]["decision"],
        },
    }
    if receipts:
        fields["calculation_id"] = {
            "type": "string",
            "description": (
                "仅无原件直接读数的推算行填本轮 calculation 回执 ID；"
                "已填 ref/value/missing 时必须省略。"
            ),
        }
    return {
        "items": {
            "type": "array",
            "minItems": 1,
            "maxItems": 20,
            "description": (
                "按 id 新增。先填 id、flow、process、kind 与可选 role、map_as、"
                "parent_id、basis，再填 exchange 与 ref、value、unit。"
                "汇总加 map_as，分项加 parent_id。"
            ),
            "items": {
                "type": "object",
                "required": required,
                "additionalProperties": False,
                "properties": fields,
            },
        }
    }


def _calc_placeholder_token(receipt):
    if not isinstance(receipt, str):
        return False
    token = receipt.strip()
    return (
        not token
        or token in _CALC_PLACEHOLDERS
        or bool(re.fullmatch(r"calc_0+", token))
    )


def _classify(item, plan):
    if "role" not in item:
        kind = item.get("kind")
        if isinstance(kind, str) and kind.strip() in ("parameter", "参数"):
            raise ValueError(
                "无流向参数须显式传 \"role\": \"parameter\"，不要只写 kind。"
            )
        item["role"] = (
            "total"
            if "map_as" in item
            else "component"
            if "parent_id" in item
            else "flow"
        )
    role = item["role"]
    if (role == "total") != ("map_as" in item):
        raise ValueError("仅汇总行填 map_as，选 total 或 components。")
    if role == "component" and "parent_id" not in item:
        raise ValueError("分项请填 parent_id 指向直属汇总行。")
    if role not in ("component", "total") and "parent_id" in item:
        raise ValueError("仅分项和小计填 parent_id。")
    misplaced = [
        key
        for key in ("flow", "kind")
        if isinstance(item.get(key), str) and item.get(key) in _EXCHANGES
    ]
    if role != "parameter" and misplaced and item.get("exchange") not in _EXCHANGES:
        token = item[misplaced[0]]
        raise ValueError(
            f"{'、'.join(misplaced)} 填了流向枚举 {token}，"
            "请把该值移入 exchange，并在 flow 填写原件物料名。"
        )
    if role == "parameter":
        if {"direction", "exchange"} & item.keys():
            raise ValueError("参数请删去 direction 和 exchange。")
    elif item.get("exchange") in _EXCHANGES:
        exchange, direction = item["exchange"].split("_")
        if item.get("direction", direction) != direction:
            raise ValueError("direction 与 exchange 冲突，请核对流向。")
        item.update(exchange=exchange, direction=direction)
    elif "exchange" not in item:
        raise ValueError(
            f"role={role} 须填带方向的 exchange（可选 external_input、external_output、"
            "internal_input、internal_output、emission_output、waste_output；"
            "仅无流向参数用 role='parameter' 并省略 exchange）。"
        )
    elif "direction" not in item:
        raise ValueError("请补 direction，选 input 或 output。")
    if "basis" not in item:
        if role in ("observation", "parameter") or not plan.get("basis"):
            raise ValueError(
                f"role={role} 不能默认沿用计划基准，请显式填该行计量基准 basis。"
            )
        item["basis"] = plan["basis"]
    if "scenario" not in item:
        if plan.get("scenarios"):
            raise ValueError("计划有情景，请填该行 scenario。")
        item["scenario"] = "未指定"


def _source(control, aliases, ref, field, value, unit=None):
    source, _, locator = ref.partition("#")
    sid = aliases.get(source)
    if not sid:
        raise ValueError("ref 用已绑定原件，如 S1#L3。")
    locator = locator.strip()
    if not (
        text_evidence.line_locator(locator) or text_evidence.paragraph_locator(locator)
    ):
        if text_evidence.pdf_locator(locator):
            text_evidence.check_pdf_locator(
                control.project, control.spec["metadata"], sid, locator
            )
        elif "!" not in locator:
            raise ValueError("ref 定位须为行号、段落、单元格或 PDF 页码/区域。")
        else:
            actual = cell_evidence.read_cell(
                control.project, control.spec["metadata"], sid, locator
            )
            if value != actual:
                raise ValueError("单元格与读数不符，请照录原值。")
    raw = {"value": value}
    if unit is not None:
        raw["unit"] = unit
    return dict(
        origin="source",
        actor=control.actor,
        fields=[field],
        ref=f"{sid}#{locator}",
        raw=raw,
    )


def _prepare(control, entry, aliases):
    item = entry.copy()
    _classify(item, control.spec["metadata"].get("plan_fields", {}))
    if "calculation_id" in item:
        receipt = item.pop("calculation_id")
        conflict = {"missing", "value", "correction", "ref"} & item.keys()
        exists = False
        if isinstance(receipt, str) and receipt.strip():
            try:
                calculations.read_record(
                    calculations.directory(control.project, control.spec["run_id"]),
                    receipt,
                )
                exists = True
            except (TypeError, ValueError, OSError, KeyError):
                exists = False
        evidence = {"ref", "value", "missing"} & item.keys()
        placeholder = (
            not exists and bool(evidence) and _calc_placeholder_token(receipt)
        )
        if not placeholder:
            if not exists and conflict:
                shown = receipt if isinstance(receipt, str) and receipt.strip() else receipt
                raise ValueError(
                    f"本轮不存在计算回执 {shown}；原件直接读数或缺量请删去 calculation_id"
                    "（保留 ref、value、unit 或 missing）。"
                )
            if exists and conflict:
                raise ValueError(
                    "采用真实 calculation_id 时请只保留 calculation_id，删去 value、ref、missing"
                    "（若该行为原件直接读数则请删去 calculation_id）。"
                )
            if not isinstance(receipt, str) or not receipt.strip():
                raise ValueError(
                    "请提供本轮有效的 calculation_id，或改填原件 ref、value、unit 或 missing。"
                )
            trace = dict(
                origin="derived",
                actor=control.actor,
                fields=["quantity"],
                ref=receipt,
                calculation_id=receipt,
            )
            item.update(state="known", trace=[trace])
            _fill(control.project, control.spec["run_id"], item)
            return item
    if "ref" not in item:
        raise ValueError("请填原文 ref，如 S1#L3。")
    ref = item.pop("ref")
    if missing := item.pop("missing", None):
        if "value" in item or "correction" in item:
            raise ValueError("缺量只填 missing 和 ref，不填 value 或 correction。")
        if re.fullmatch(r"[\d.,+−eE\-\s]+", missing):
            raise ValueError("missing 请照录说明缺量的原文，不填数字。")
        reason = item.setdefault("reason", missing)
        item.setdefault("unit", None)
        source = _source(control, aliases, ref, "missing", missing)
        unsupported = dict(
            origin="unsupported",
            fields=["quantity"],
            actor=control.actor,
            reason=reason,
        )
        return dict(item, quantity=None, state="unknown", trace=[source, unsupported])
    if "value" not in item or "unit" not in item:
        raise ValueError("请填原始 value 和 unit，缺量时改填 missing 原文。")
    value = item.pop("value")
    original = _source(control, aliases, ref, "quantity", value, item["unit"])
    traces = [original]
    if correction := item.pop("correction", None):
        if correction.get("ref") == ref and correction.get("value") == value:
            correction = None
        else:
            reason = correction.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("真实更正须填写非空 reason。")
            change = dict(correction, actor=control.actor)
            corrected = _source(
                control,
                aliases,
                change.pop("ref"),
                "correction_value",
                change["value"],
                item["unit"],
            )
            original["correction"] = change
            traces.append(corrected)
            if change["decision"] == "adopted":
                value = change["value"]
    return dict(item, quantity=value, state="known", trace=traces)


def plan(control, items):
    """Append verified rows only. Replaying the same evidence never mutates the draft."""
    spec = control.spec
    current = control.project.read(spec["key"])
    doc = current["data"]
    if current["revision"] != control.revision:
        raise ValueError("主稿已变更，请先用 schema.read 核对。")
    if not control.project.workspace:
        raise ValueError("请在绑定原件的工作区登记读数。")
    metadata = spec["metadata"]
    bound = {s["id"] for s in metadata["sources"]}
    aliases = {
        f"S{i}": s["id"] for i, s in enumerate(spec["sources"], 1) if s["id"] in bound
    }
    aliases.update({sid: sid for sid in aliases.values()})
    rows = list(doc["data"]["items"])
    existing = {row["id"]: row for row in rows}
    if len({entry["id"] for entry in items}) != len(items):
        raise ValueError("items 中 id 重复，每笔读数须有独立 id。")
    patch, submitted = [], []
    for entry in items:
        key = entry["id"]
        try:
            row = _prepare(control, entry, aliases)
        except ValueError as exc:
            raise ValueError(f"id={key} {exc}") from exc
        submitted.append(row)
        if key in existing:
            if row != existing[key]:
                raise ValueError(
                    f"id={key} 已存在且内容不同，核稿后用 item_id 和 fields 修订。"
                )
            continue
        if any(dict(r, id=key) == row for r in rows):
            raise ValueError(f"id={key} 与已登记读数重复，请核对原件。")
        rows.append(row)
        patch.append(dict(op="add", path="/data/items/-", value=row))
    # Use the frozen row and grouping rules. Coverage and the delivery basis
    # are document-level decisions, verified on validate/deliver.
    schema = spec["schema"].copy()
    schema.pop("allOf", None)
    draft = dict(doc, data={"items": rows})
    issues = validate(draft, schema, metadata, draft=True)
    if not issues and any("calculation_id" in entry for entry in items):
        records = {}
        folder = calculations.directory(control.project, spec["run_id"])
        issues = calculations.collect(folder, draft, records)
        if not issues:
            issues = cell_evidence.check_calculation_inputs(
                control.project,
                metadata,
                records,
                foreground=True,
            )
    if not issues:
        rows = submitted
        issues = cell_evidence.check_cells(
            control.project,
            dict(type="foreground@5", data={"items": submitted}),
            metadata,
            strict_lines=True,
        )
    if issues:
        problem = issues[0]
        path = problem["path"]
        match = re.match(r"/data/items/(\d+)", path)
        if match:
            path = f"id={rows[int(match[1])]['id']}" + path[match.end() :]
        raise ValueError(f"{path} {problem['message']}")
    return patch


def _rows(path, value):
    if path == "" and isinstance(value, dict):
        path, value = "/data", value.get("data")
    if path == "/data" and isinstance(value, dict):
        path, value = "/data/items", value.get("items")
    if path == "/data/items" and isinstance(value, list):
        yield from value
    elif re.fullmatch(r"/data/items/(?:-|0|[1-9][0-9]*)", path):
        yield value


def _fill(project, run, row):
    if not isinstance(row, dict) or not isinstance(row.get("trace"), list):
        return
    links = [t for t in row["trace"] if isinstance(t, dict) and "calculation_id" in t]
    for trace in links:
        if (
            trace.get("origin") != "derived"
            or not isinstance(trace.get("fields"), list)
            or "quantity" not in trace["fields"]
        ):
            continue
        fields = (
            (row, "quantity"),
            (row, "unit"),
            (trace, "formula"),
            (trace, "inputs"),
        )
        if all(key in target for target, key in fields):
            continue
        if len(links) != 1:
            raise ValueError("同一行只能采用一份计算回执。")
        try:
            record = calculations.read_record(
                calculations.directory(project, run),
                trace["calculation_id"],
                verify_precision=True,
            )
        except (TypeError, ValueError, OSError) as exc:
            raise ValueError("请提供本轮有效的 calculation_id 或重新计算。") from exc
        for target, key in fields:
            if key in target and not Draft202012Validator(
                {"const": record[key]}
            ).is_valid(target[key]):
                raise ValueError(f"{key} 与采用的计算回执不一致，请核对后再写入。")
            target[key] = record[key]


def expand(project, run, patch):
    """Only whole rows can opt in. Leave complete drafts to validate/deliver."""
    result = deepcopy(patch)
    for change in result:
        if change["op"] in ("add", "replace"):
            for row in _rows(change["path"], change.get("value")):
                _fill(project, run, row)
    return result
