"""Narrow foreground@5 write actions, each validated before committing the draft."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Never

from harness.tools.calculation.main import (
    CalculationError,
    _evaluate,
    _number,
    _quantity,
)

from . import (
    calculations,
    cell_evidence,
    foreground_selection,
    schema_fields,
    text_evidence,
)
from .definitions import validate
from .foreground_edit import _EXCHANGES, _fill, _source

ACTIONS = (
    "set_summary",
    "declare_no_data",
    "add_flows",
    "add_observations",
    "add_parameters",
    "add_missing",
    "add_missing_observations",
    "add_missing_parameters",
    "add_grouped_flows",
    "add_grouped_subtotal",
    "group_items",
    "adopt_calculated_flow",
    "adopt_calculated_observation",
    "adopt_calculated_parameter",
    "add_derived_flow",
    "add_derived_observation",
    "add_derived_parameter",
    "correct_item",
    "remove_item",
)
RECEIPT_ACTIONS = frozenset(
    {
        "adopt_calculated_flow",
        "adopt_calculated_observation",
        "adopt_calculated_parameter",
    }
)
DERIVED_ACTIONS = frozenset(
    {
        "add_derived_flow",
        "add_derived_observation",
        "add_derived_parameter",
    }
)
_TEXT = {"type": "string", "minLength": 1, "pattern": r"\S"}
_EXCHANGE_HELP = (
    "按本工序边界判断：本工序消耗的物料、水、能源（含接收处理的废料）记 external_input；本工序产生的产品、副产品记 external_output，废物记 waste_output，排放记 emission_output；厂内工序间流转区分提供方 internal_output 与接收方 internal_input。计算方式不决定流向，无流向参数用 add_parameters。"
)
_REF_HELP = (
    "已绑定原件定位，如 S1#L3、S2#表名!B2、S3#word/document.xml#P2、"
    "S4#p.1 或 S4#p.1@0.5,0,1,0.5。"
)
_CALC_ID = {"type": "string", "pattern": r"^calc_[0-9a-f]{24}$", "maxLength": 29}


def _object(properties, required=None):
    keys = list(properties)
    return {
        "type": "object",
        "properties": properties,
        "required": list(required if required is not None else keys),
        "additionalProperties": False,
    }


def _rows(item_schema):
    return {
        "type": "array",
        "minItems": 1,
        "maxItems": 20,
        "items": item_schema,
    }


def _plan(control):
    return control.spec.get("metadata", {}).get("plan_fields", {}) or {}


def _scenario_field(plan):
    return {"scenario": {**_TEXT, "description": "计划中的情景名。"}} if plan.get(
        "scenarios"
    ) else {}


def _identity():
    return {
        "id": _TEXT,
        "flow": {**_TEXT, "description": "原件物料或参数名。"},
        "process": {**_TEXT, "description": "原件中的工序或活动名称。"},
        "kind": {**_TEXT, "description": "类别词，如 material、energy、time。"},
    }


def _exchange():
    return {
        "exchange": {
            "enum": list(_EXCHANGES),
            "description": _EXCHANGE_HELP,
        }
    }


def _reading():
    return {
        "ref": {**_TEXT, "description": _REF_HELP},
        "value": {"type": "number", "description": "原件数值读数。"},
        "unit": {**_TEXT, "description": "原件读数单位，无量纲填 1。"},
    }


def _row_schema(plan, extra):
    fields = {**_identity(), **extra, **_scenario_field(plan)}
    return _object(fields)


def _input_schema():
    return {
        "type": "object",
        "required": ["name", "quantity", "unit"],
        "properties": {
            "name": {**_TEXT, "description": "公式变量名用 a、x_1 等，不能含点号或中文。跨行原编号填 item_id。"},
            "quantity": {"type": "number"},
            "unit": _TEXT,
            "ref": {**_TEXT, "description": _REF_HELP},
            "observation": {
                **_TEXT,
                "description": "同行原始读数字段名。",
            },
            "item_id": {
                **_TEXT,
                "description": "跨行引用本清单 known 行的 id。",
            },
            "calculation_id": _CALC_ID,
        },
        "not": {"required": ["observation", "item_id"]},
        "additionalProperties": False,
    }


def _derived_fields():
    return {
        "quantity": {"type": "number", "description": "公式计算结果，须与 inputs 一致。"},
        "unit": {**_TEXT, "description": "结果单位，无量纲填 1。"},
        "ref": {**_TEXT, "description": _REF_HELP},
        "formula": {**_TEXT, "description": "用 inputs 中的变量名列式，支持 + - * / 和括号。"},
        "inputs": {
            "type": "array",
            "minItems": 1,
            "items": _input_schema(),
        },
    }


def descriptors(control_spec, *, receipts=False):
    """Advertise only the narrow actions this role is allowed to call."""
    plan = (control_spec.get("metadata") or {}).get("plan_fields") or {}
    flow_row = _row_schema(plan, {**_exchange(), **_reading()})
    observation_row = _row_schema(
        plan, {"basis": _TEXT, **_exchange(), **_reading()}
    )
    parameter_row = _row_schema(plan, {"basis": _TEXT, **_reading()})
    missing_flow = _row_schema(
        plan,
        {
            **_exchange(),
            "ref": {**_TEXT, "description": _REF_HELP},
            "missing": {**_TEXT, "description": "照录说明缺量的原文。"},
        },
    )
    missing_observation = _row_schema(
        plan,
        {
            "basis": _TEXT,
            **_exchange(),
            "ref": {**_TEXT, "description": _REF_HELP},
            "missing": {**_TEXT, "description": "照录说明缺量的原文。"},
        },
    )
    missing_parameter = _row_schema(
        plan,
        {
            "basis": _TEXT,
            "ref": {**_TEXT, "description": _REF_HELP},
            "missing": {**_TEXT, "description": "照录说明缺量的原文。"},
        },
    )
    grouped_total = _object(
        {
            **_identity(),
            **_exchange(),
            **_reading(),
            "map_as": {"enum": ["total", "components"]},
            **_scenario_field(plan),
        }
    )
    grouped_subtotal = _object(
        {
            **_identity(),
            **_exchange(),
            **_reading(),
            "map_as": {"enum": ["total", "components"]},
            "parent_id": _TEXT,
            **_scenario_field(plan),
        }
    )
    component_row = _row_schema(plan, {**_exchange(), **_reading()})
    adopt_flow = _object(
        {
            **_identity(),
            **_exchange(),
            "calculation_id": _CALC_ID,
            **_scenario_field(plan),
        }
    )
    adopt_observation = _object(
        {
            **_identity(),
            "basis": _TEXT,
            **_exchange(),
            "calculation_id": _CALC_ID,
            **_scenario_field(plan),
        }
    )
    adopt_parameter = _object(
        {
            **_identity(),
            "basis": _TEXT,
            "calculation_id": _CALC_ID,
            **_scenario_field(plan),
        }
    )
    derived_flow = _object(
        {**_identity(), **_exchange(), **_derived_fields(), **_scenario_field(plan)}
    )
    derived_observation = _object(
        {
            **_identity(),
            "basis": _TEXT,
            **_exchange(),
            **_derived_fields(),
            **_scenario_field(plan),
        }
    )
    derived_parameter = _object(
        {
            **_identity(),
            "basis": _TEXT,
            **_derived_fields(),
            **_scenario_field(plan),
        }
    )
    tools = {
        "set_summary": (
            "写入参考流、覆盖情况和缺口。coverage 选 complete 或 partial。",
            _object(
                {
                    "reference_flow": _object(
                        {
                            "name": _TEXT,
                            "quantity": {"type": "number", "exclusiveMinimum": 0},
                            "unit": _TEXT,
                        }
                    ),
                    "coverage": {"enum": ["complete", "partial"]},
                    "gaps": {"type": "array", "items": _TEXT},
                }
            ),
        ),
        "declare_no_data": (
            "声明范围内无可用资料。当前清单须为空。",
            _object(
                {
                    "evidence": {
                        "type": "array",
                        "minItems": 1,
                        "items": _TEXT,
                    },
                    "gaps": {"type": "array", "minItems": 1, "items": _TEXT},
                }
            ),
        ),
        "add_flows": (
            "登记原件直接流。rows 每行字段全部必填。",
            _object({"rows": _rows(flow_row)}),
        ),
        "add_observations": (
            "登记其他基准的原始流。rows 每行须填 basis 和带方向的 exchange。",
            _object({"rows": _rows(observation_row)}),
        ),
        "add_parameters": (
            "登记无流向参数。rows 每行须填 basis，不含 exchange。",
            _object({"rows": _rows(parameter_row)}),
        ),
        "add_missing": (
            "登记缺量流。missing 照录原文，不填数字。",
            _object({"rows": _rows(missing_flow)}),
        ),
        "add_missing_observations": (
            "登记其他基准的缺量原始流。",
            _object({"rows": _rows(missing_observation)}),
        ),
        "add_missing_parameters": (
            "登记缺量的无流向参数。",
            _object({"rows": _rows(missing_parameter)}),
        ),
        "add_grouped_flows": (
            "一次提交最上层汇总及其直属分项，避免漏分组。",
            _object(
                {
                    "total": grouped_total,
                    "components": _rows(component_row),
                }
            ),
        ),
        "add_grouped_subtotal": (
            "一次提交小计及其直属分项。parent_id 指向已有 total 行。",
            _object(
                {
                    "total": grouped_subtotal,
                    "components": _rows(component_row),
                }
            ),
        ),
        "group_items": (
            "把已登记行标为汇总和分项。",
            _object(
                {
                    "total_id": _TEXT,
                    "component_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": _TEXT,
                        "uniqueItems": True,
                    },
                    "map_as": {"enum": ["total", "components"]},
                }
            ),
        ),
        "correct_item": (
            "同基准同单位，传 ref、value、decision 追加读数，或传 selected 改选已有编号。",
            _object(
                {
                    "item_id": _TEXT,
                    "ref": {**_TEXT, "description": _REF_HELP},
                    "value": {"type": "number"},
                    "reason": _TEXT,
                    "decision": {
                        "enum": ["candidate", "select", "pending", "proposed", "adopted", "rejected"],
                        "description": "候选用 candidate 保持原选择、select 采用新值、pending 待定。勘误用 proposed、adopted 或 rejected。",
                    },
                    "selected": {
                        "type": ["string", "null"],
                        "pattern": "^E[1-9][0-9]*$",
                        "description": "采用本行已有编号，如 E2。待定填 null。",
                    },
                },
                required=["item_id", "reason"],
            ) | {
                "if": {"required": ["selected"]},
                "then": {"properties": {"ref": False, "value": False, "decision": False}},
                "else": {"required": ["ref", "value", "decision"]},
            },
        ),
        "remove_item": (
            "删除未被其他行引用的草稿行。",
            _object({"item_id": _TEXT}),
        ),
    }
    if receipts:
        tools["adopt_calculated_flow"] = (
            "采用本轮计算回执登记流。quantity 和 unit 由回执带入。",
            adopt_flow,
        )
        tools["adopt_calculated_observation"] = (
            "采用本轮计算回执登记其他基准原始流。",
            adopt_observation,
        )
        tools["adopt_calculated_parameter"] = (
            "采用本轮计算回执登记无流向参数。",
            adopt_parameter,
        )
    tools["add_derived_flow"] = (
        "登记手工推算流。写入 formula 和 inputs，不带 calculation_id。",
        derived_flow,
    )
    tools["add_derived_observation"] = (
        "登记手工推算的其他基准原始流。",
        derived_observation,
    )
    tools["add_derived_parameter"] = (
        "登记手工推算的无流向参数。",
        derived_parameter,
    )
    return tools


def _aliases(control):
    spec = control.spec
    bound = {s["id"] for s in spec["metadata"]["sources"]}
    aliases = {
        f"S{i}": s["id"] for i, s in enumerate(spec["sources"], 1) if s["id"] in bound
    }
    aliases.update({sid: sid for sid in aliases.values()})
    return aliases


def _require_revision(control):
    current = control.project.read(control.spec["key"])
    if current["revision"] != control.revision:
        raise ValueError("主稿已变更，请先用 schema.read 核对。")
    if not control.project.workspace:
        raise ValueError("请在绑定原件的工作区登记读数。")
    return current


def _scenario(entry, plan):
    if "scenario" in entry:
        return entry["scenario"]
    if plan.get("scenarios"):
        raise ValueError("scenario 违反约束：计划含情景时该字段必填。")
    return "未指定"


def _basis_for_flow(plan):
    basis = plan.get("basis")
    if not isinstance(basis, str) or not basis.strip():
        raise ValueError("basis 违反约束：计划未给出可沿用的计量基准。")
    return basis


def _classify_exchange(exchange):
    if exchange not in _EXCHANGES:
        raise ValueError("exchange 违反约束：须为带方向的交换类型。")
    kind, direction = exchange.split("_")
    return kind, direction


def _row_error(index, item_id, message) -> Never:
    label = f"rows[{index}]"
    if item_id:
        label += f" (id={item_id})"
    raise ValueError(f"{label} {message}")


def _prepare_source_row(control, aliases, entry, *, role, missing=False, index=None):
    plan = _plan(control)
    item_id = entry.get("id")
    try:
        row = {
            "id": entry["id"],
            "role": role,
            "flow": entry["flow"],
            "process": entry["process"],
            "kind": entry["kind"],
            "scenario": _scenario(entry, plan),
        }
        if role == "parameter":
            row["basis"] = entry["basis"]
        elif role == "observation":
            row["basis"] = entry["basis"]
            exchange, direction = _classify_exchange(entry["exchange"])
            row.update(exchange=exchange, direction=direction)
        else:
            row["basis"] = entry.get("basis") or _basis_for_flow(plan)
            exchange, direction = _classify_exchange(entry["exchange"])
            row.update(exchange=exchange, direction=direction)
        if missing:
            text = entry["missing"]
            if re.fullmatch(r"[\d.,+−eE\-\s]+", text):
                raise ValueError("missing 违反约束：须照录说明缺量的原文，不能填数字。")
            source = _source(control, aliases, entry["ref"], "missing", text)
            unsupported = dict(
                origin="unsupported",
                fields=["quantity"],
                actor=control.actor,
                reason=text,
            )
            row.update(
                quantity=None,
                unit=None,
                state="unknown",
                reason=text,
                trace=[source, unsupported],
            )
        else:
            source = _source(
                control, aliases, entry["ref"], "quantity", entry["value"], entry["unit"]
            )
            row.update(
                quantity=entry["value"],
                unit=entry["unit"],
                state="known",
                trace=[source],
            )
        return row
    except ValueError as exc:
        if index is None:
            raise
        _row_error(index, item_id, str(exc))


def _prepare_receipt_row(control, entry, *, role):
    plan = _plan(control)
    receipt = entry["calculation_id"]
    try:
        calculations.read_record(
            calculations.directory(control.project, control.spec["run_id"]),
            receipt,
        )
    except (TypeError, ValueError, OSError, KeyError) as exc:
        raise ValueError("calculation_id 违反约束：本轮不存在该计算回执。") from exc
    row = {
        "id": entry["id"],
        "role": role,
        "flow": entry["flow"],
        "process": entry["process"],
        "kind": entry["kind"],
        "scenario": _scenario(entry, plan),
        "state": "known",
        "trace": [
            dict(
                origin="derived",
                actor=control.actor,
                fields=["quantity"],
                ref=receipt,
                calculation_id=receipt,
            )
        ],
    }
    if role == "parameter":
        row["basis"] = entry["basis"]
    elif role == "observation":
        row["basis"] = entry["basis"]
        exchange, direction = _classify_exchange(entry["exchange"])
        row.update(exchange=exchange, direction=direction)
    else:
        row["basis"] = _basis_for_flow(plan)
        exchange, direction = _classify_exchange(entry["exchange"])
        row.update(exchange=exchange, direction=direction)
    _fill(control.project, control.spec["run_id"], row)
    return row


def _derived_ref(control, aliases, ref):
    source, _, locator = ref.partition("#")
    sid = aliases.get(source)
    if not sid:
        raise ValueError("ref 违反约束：用已绑定原件，如 S1#L3。")
    locator = locator.strip()
    if not (
        text_evidence.line_locator(locator) or text_evidence.paragraph_locator(locator)
    ):
        if text_evidence.pdf_locator(locator):
            text_evidence.check_pdf_locator(
                control.project, control.spec["metadata"], sid, locator
            )
        elif "!" not in locator:
            raise ValueError(
                "ref 违反约束：定位须为行号、段落、单元格或 PDF 页码/区域。"
            )
    return f"{sid}#{locator}"


def _resolved_inputs(control, aliases, entry):
    resolved = []
    names = set()
    for index, item in enumerate(entry["inputs"]):
        current = dict(item)
        name = current["name"]
        if name in names:
            raise ValueError(f"inputs[{index}] 违反约束：变量名 {name} 重复。")
        names.add(name)
        if "ref" in current:
            current["ref"] = _derived_ref(control, aliases, current["ref"])
        if "observation" in current and "item_id" in current:
            raise ValueError(
                f"inputs[{index}] 违反约束：同行原始读数用 observation，跨行引用用 item_id，不能同时填写。"
            )
        resolved.append(current)
    return resolved


def _check_formula(formula, inputs, quantity):
    variables = {}
    for item in inputs:
        try:
            variables[item["name"]] = _number(item["quantity"])
        except CalculationError as exc:
            raise ValueError(f"inputs 违反约束：{exc}") from exc
    try:
        value, named = _evaluate(formula.strip(), variables)
        if inputs and not named:
            raise ValueError("formula 未使用 inputs，请用变量名列式。")
        expected = _quantity(value)
    except ZeroDivisionError:
        raise ValueError("formula 违反约束：分母为零，请检查输入值。") from None
    except CalculationError as exc:
        raise ValueError(f"formula 违反约束：{exc}") from exc
    if quantity != expected:
        raise ValueError("quantity 违反约束：与公式及 inputs 的计算结果不一致。")


def _prepare_derived_row(control, aliases, entry, *, role):
    plan = _plan(control)
    inputs = _resolved_inputs(control, aliases, entry)
    _check_formula(entry["formula"], inputs, entry["quantity"])
    row = {
        "id": entry["id"],
        "role": role,
        "flow": entry["flow"],
        "process": entry["process"],
        "kind": entry["kind"],
        "scenario": _scenario(entry, plan),
        "quantity": entry["quantity"],
        "unit": entry["unit"],
        "state": "known",
        "trace": [
            dict(
                origin="derived",
                actor=control.actor,
                fields=["quantity"],
                ref=_derived_ref(control, aliases, entry["ref"]),
                formula=entry["formula"],
                inputs=inputs,
            )
        ],
    }
    if role == "parameter":
        row["basis"] = entry["basis"]
    elif role == "observation":
        row["basis"] = entry["basis"]
        exchange, direction = _classify_exchange(entry["exchange"])
        row.update(exchange=exchange, direction=direction)
    else:
        row["basis"] = _basis_for_flow(plan)
        exchange, direction = _classify_exchange(entry["exchange"])
        row.update(exchange=exchange, direction=direction)
    return row


def _append_rows(control, rows, new_rows):
    existing = {row["id"]: row for row in rows}
    patch, submitted = [], []
    seen = set()
    for index, row in enumerate(new_rows):
        key = row["id"]
        if key in seen:
            _row_error(index, key, "id 违反约束：同一批提交中 id 重复。")
        seen.add(key)
        submitted.append(row)
        if key in existing:
            if row != existing[key]:
                _row_error(index, key, "id 违反约束：该行已存在且内容不同。")
            continue
        if any(dict(r, id=key) == row for r in rows):
            _row_error(index, key, "违反约束：与已登记读数重复。")
        rows.append(row)
        patch.append(dict(op="add", path="/data/items/-", value=row))
    return patch, submitted


def _locate_issue(path, rows, submitted):
    match = re.match(r"/data/items/(\d+)", path)
    if not match:
        return path
    index = int(match[1])
    pool = rows if index < len(rows) else submitted
    if index >= len(pool):
        return path
    item_id = pool[index]["id"]
    submitted_ids = [row["id"] for row in submitted]
    if item_id in submitted_ids:
        return f"rows[{submitted_ids.index(item_id)}] (id={item_id})" + path[match.end() :]
    return f"id={item_id}" + path[match.end() :]


def _check_draft(control, doc, rows, submitted, *, receipts=False):
    schema = control.spec["schema"].copy()
    schema.pop("allOf", None)
    draft = dict(doc, data={"items": rows})
    issues = validate(draft, schema, control.spec["metadata"], draft=True)
    if not issues and receipts:
        records = {}
        folder = calculations.directory(control.project, control.spec["run_id"])
        issues = calculations.collect(folder, draft, records)
        if not issues:
            issues = cell_evidence.check_calculation_inputs(
                control.project,
                control.spec["metadata"],
                records,
                foreground=True,
            )
    if not issues:
        issues = cell_evidence.check_cells(
            control.project,
            dict(type="foreground@5", data={"items": submitted or rows}),
            control.spec["metadata"],
            strict_lines=True,
        )
    if issues:
        problem = issues[0]
        path = _locate_issue(problem["path"], rows, submitted)
        raise ValueError(f"{path} {problem['message']}")


def _commit(control, patch, *, item_id=None, remove_id=None):
    if not patch:
        return {"ok": True, "revision": control.revision}
    updated = control.project.edit(
        control.spec["key"],
        control.spec["owner"],
        control.revision,
        patch,
        control.actor,
        edit_schema=control.spec["schema"],
        item_id=item_id,
        remove_id=remove_id,
    )
    control.revision = updated["revision"]
    return {"ok": True, "revision": control.revision}


def _add_prepared(control, prepared, *, receipts=False):
    current = _require_revision(control)
    doc = current["data"]
    rows = list(doc["data"]["items"])
    patch, submitted = _append_rows(control, rows, prepared)
    _check_draft(control, doc, rows, submitted, receipts=receipts)
    return _commit(control, patch)


def write(control, name, args):
    if name not in ACTIONS:
        raise ValueError("不支持的操作。")
    if name == "set_summary":
        return _set_summary(control, args)
    if name == "declare_no_data":
        return _declare_no_data(control, args)
    if name in {
        "add_flows",
        "add_observations",
        "add_parameters",
        "add_missing",
        "add_missing_observations",
        "add_missing_parameters",
    }:
        return _add_rows(control, name, args["rows"])
    if name in {"add_grouped_flows", "add_grouped_subtotal"}:
        return _add_grouped(control, name, args)
    if name == "group_items":
        return _group_items(control, args)
    if name in RECEIPT_ACTIONS:
        return _adopt(control, name, args)
    if name in DERIVED_ACTIONS:
        return _add_derived(control, name, args)
    if name == "correct_item":
        return _correct_item(control, args)
    if name == "remove_item":
        return _remove_item(control, args)
    raise ValueError("不支持的操作。")


def _set_summary(control, args):
    current = _require_revision(control)
    coverage = args["coverage"]
    gaps = args["gaps"]
    if coverage == "complete" and gaps:
        raise ValueError("gaps 违反约束：coverage=complete 时 gaps 须为空数组。")
    if coverage == "partial" and not gaps:
        raise ValueError("gaps 违反约束：coverage=partial 时 gaps 须为非空数组。")
    fields = {
        "reference_flow": args["reference_flow"],
        "coverage": coverage,
        "gaps": gaps,
    }
    patch = schema_fields.plan_edit(control.spec["schema"], current["data"], {"fields": fields})
    return _commit(control, patch)


def _declare_no_data(control, args):
    current = _require_revision(control)
    if current["data"]["data"]["items"]:
        raise ValueError("items 违反约束：declare_no_data 要求当前清单为空。")
    fields = {
        "coverage": "no_data",
        "evidence": args["evidence"],
        "gaps": args["gaps"],
    }
    patch = schema_fields.plan_edit(control.spec["schema"], current["data"], {"fields": fields})
    return _commit(control, patch)


def _add_rows(control, name, entries):
    aliases = _aliases(control)
    role = {
        "add_flows": "flow",
        "add_observations": "observation",
        "add_parameters": "parameter",
        "add_missing": "flow",
        "add_missing_observations": "observation",
        "add_missing_parameters": "parameter",
    }[name]
    missing = name.startswith("add_missing")
    prepared = [
        _prepare_source_row(
            control, aliases, entry, role=role, missing=missing, index=index
        )
        for index, entry in enumerate(entries)
    ]
    return _add_prepared(control, prepared)


def _add_grouped(control, name, args):
    aliases = _aliases(control)
    total = dict(args["total"])
    components = args["components"]
    try:
        parent = _prepare_source_row(control, aliases, total, role="total")
    except ValueError as exc:
        raise ValueError(f"total (id={total.get('id')}) {exc}") from exc
    parent["map_as"] = total["map_as"]
    if name == "add_grouped_subtotal":
        parent["parent_id"] = total["parent_id"]
    prepared = [parent]
    for index, entry in enumerate(components):
        child = _prepare_source_row(
            control, aliases, entry, role="component", index=index
        )
        child["parent_id"] = parent["id"]
        prepared.append(child)
    return _add_prepared(control, prepared)


def _group_items(control, args):
    current = _require_revision(control)
    doc = current["data"]
    rows = deepcopy(doc["data"]["items"])
    by_id = {row["id"]: row for row in rows}
    total_id = args["total_id"]
    total = by_id.get(total_id)
    if not total:
        raise ValueError(f"total_id 违反约束：清单中没有 id={total_id}。")
    if total["role"] not in ("flow", "total"):
        raise ValueError(f"total_id (id={total_id}) 违反约束：只能把 flow 或 total 标为汇总。")
    total["role"] = "total"
    total["map_as"] = args["map_as"]
    total.pop("parent_id", None)
    patch = []
    index = {row["id"]: i for i, row in enumerate(rows)}
    patch.append(
        dict(op="replace", path=f"/data/items/{index[total_id]}", value=total)
    )
    for component_id in args["component_ids"]:
        child = by_id.get(component_id)
        if not child:
            raise ValueError(f"component_ids 违反约束：清单中没有 id={component_id}。")
        if child["role"] not in ("flow", "component", "total"):
            raise ValueError(
                f"component_ids (id={component_id}) 违反约束：该行不能作为分项。"
            )
        if component_id == total_id:
            raise ValueError("component_ids 违反约束：汇总行不能同时作为自己的分项。")
        child["role"] = "component" if child["role"] != "total" else "total"
        if child["role"] == "component":
            child.pop("map_as", None)
        child["parent_id"] = total_id
        patch.append(
            dict(op="replace", path=f"/data/items/{index[component_id]}", value=child)
        )
    _check_draft(control, doc, rows, rows)
    # One locked edit keeps grouping atomic. Passing item_id satisfies the
    # indexed-path guard; identity order is unchanged because rows are replaced
    # in place.
    return _commit(control, patch, item_id=total_id)


def _adopt(control, name, args):
    role = {
        "adopt_calculated_flow": "flow",
        "adopt_calculated_observation": "observation",
        "adopt_calculated_parameter": "parameter",
    }[name]
    row = _prepare_receipt_row(control, args, role=role)
    return _add_prepared(control, [row], receipts=True)


def _add_derived(control, name, args):
    _require_revision(control)
    aliases = _aliases(control)
    role = {
        "add_derived_flow": "flow",
        "add_derived_observation": "observation",
        "add_derived_parameter": "parameter",
    }[name]
    row = _prepare_derived_row(control, aliases, args, role=role)
    receipts = any(item.get("calculation_id") for item in args["inputs"])
    return _add_prepared(control, [row], receipts=receipts)


def _correct_item(control, args):
    current = _require_revision(control)
    aliases = _aliases(control)
    rows = current["data"]["data"]["items"]
    item_id = args["item_id"]
    index = next((i for i, row in enumerate(rows) if row["id"] == item_id), None)
    if index is None:
        raise ValueError(f"item_id 违反约束：清单中没有 id={item_id}。")
    row = deepcopy(rows[index])
    new = None
    if "selected" not in args:
        new = _source(control, aliases, args["ref"], "quantity", args["value"], row["unit"])
    foreground_selection.choose(row, args, new, control.spec["metadata"])
    patch = [dict(op="replace", path=f"/data/items/{index}", value=row)]
    updated_rows = [*rows[:index], row, *rows[index + 1 :]]
    _check_draft(control, current["data"], updated_rows, [row])
    reply = _commit(control, patch, item_id=item_id)
    if new:
        reply["evidence_id"] = new["evidence_id"]
    reply["selected"] = row["selection"]["selected"]
    return reply


def _remove_item(control, args):
    current = _require_revision(control)
    item_id = args["item_id"]
    metadata = control.spec["metadata"]
    if item_id in foreground_selection.user_choices(metadata) or item_id in metadata.get("selection_sources", {}):
        raise ValueError("请保留父版的候选读数，通过 selected 改选。")
    rows = current["data"]["data"]["items"]
    if not any(row["id"] == item_id for row in rows):
        raise ValueError(f"item_id 违反约束：清单中没有 id={item_id}。")
    for row in rows:
        if row.get("parent_id") == item_id:
            raise ValueError(
                f"item_id (id={item_id}) 违反约束：仍有分项指向该行。"
            )
        for trace in row.get("trace", []):
            for item in trace.get("inputs", []):
                if item.get("item_id") == item_id:
                    raise ValueError(
                        f"item_id (id={item_id}) 违反约束：仍被其他行的计算引用。"
                    )
    patch = schema_fields.plan_edit(
        control.spec["schema"], current["data"], {"remove_id": item_id}
    )
    return _commit(control, patch, remove_id=item_id)
