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


def options(schema, *, receipts=False):
    defs = schema["$defs"]
    row = defs["row"]
    text = {"type": "string", "pattern": r"\S"}
    required = [
        k
        for k in row["required"]
        if k not in ("quantity", "state", "trace", "role", "unit", "scenario", "basis")
    ]
    fields: dict[str, dict] = {
        k: text for k in [*required, "unit", "scenario", "basis", "reason", "parent_id"]
    }
    for key in ("direction", "exchange", "role", "map_as"):
        fields[key] = {"enum": row["properties"][key]["enum"]}
    fields["exchange"] = {"enum": [*_EXCHANGES, *fields["exchange"]["enum"]]}
    fields["ref"] = {**text, "description": "如 S1#L3、S2#表名!A1 或 S3#Slide1#P2。"}
    fields["value"] = {"type": "number"}
    fields["missing"] = {**text, "description": "缺量时照录原文，替代 value。"}
    fields["correction"] = {
        "type": "object",
        "required": ["ref", "value", "reason", "decision"],
        "additionalProperties": False,
        "properties": {
            "ref": text,
            "value": fields["value"],
            "reason": text,
            "decision": defs["correction"]["properties"]["decision"],
        },
    }
    if receipts:
        fields["calculation_id"] = defs["calculationID"]
    return {
        "items": {
            "type": "array",
            "minItems": 1,
            "maxItems": 20,
            "description": "按 id 新增。流填 exchange 如 external_input。读数填 ref、value、unit。汇总加 map_as，分项加 parent_id。",
            "items": {
                "type": "object",
                "required": required,
                "additionalProperties": False,
                "properties": fields,
            },
        }
    }


def _classify(item, plan):
    if "role" not in item:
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
    if role == "parameter":
        if {"direction", "exchange"} & item.keys():
            raise ValueError("参数请删去 direction 和 exchange。")
    elif item.get("exchange") in _EXCHANGES:
        exchange, direction = item["exchange"].split("_")
        if item.get("direction", direction) != direction:
            raise ValueError("direction 与 exchange 冲突，请核对流向。")
        item.update(exchange=exchange, direction=direction)
    elif "exchange" not in item:
        raise ValueError("请填带方向的 exchange，如 external_input 或 waste_output。")
    elif "direction" not in item:
        raise ValueError("请补 direction，选 input 或 output。")
    if "basis" not in item:
        if role in ("observation", "parameter") or not plan.get("basis"):
            raise ValueError("请填该行计量基准 basis。")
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
        if "!" not in locator:
            raise ValueError(
                "ref 用行号、段落或单元格，其他定位用 path='data.items[]' 和 fields 填完整行。"
            )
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
    if receipt := item.pop("calculation_id", None):
        if {"missing", "value", "correction", "ref"} & item.keys():
            raise ValueError("采用 calculation_id 时请删去原件读数和 ref。")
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
    issues = validate(draft, schema, metadata)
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
