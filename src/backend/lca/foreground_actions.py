"""Narrow foreground@5 write actions, each validated before committing the draft."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Never

from harness.tools.calculation.main import (
    CalculationError,
    _evaluate,
    _number,
    _precision,
    _quantity,
    _read,
    converted,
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
_REF_HELP = "原件定位，如 S1#L3、S2#表名!B2。"
_CALC_ID = {"type": "string", "pattern": r"^calc_[0-9a-f]{24}$", "maxLength": 29}
_MAP_AS = {
    "enum": ["total", "components"],
    "description": "后续映射按 total 计入汇总，按 components 计入下级。按委托选择一侧。",
}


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
    return (
        {"scenario": {**_TEXT, "description": "计划中的情景名。"}}
        if plan.get("scenarios")
        else {}
    )


def _identity():
    return {
        "id": {**_TEXT, "description": "条目编号，原件有编号时沿用。"},
        "flow": {**_TEXT, "description": "原件物料或参数名。"},
        "process": {**_TEXT, "description": "原件中的工序或活动名称。"},
        "kind": {**_TEXT, "description": "类别词，如 material、energy、time。"},
    }


def _exchange():
    return {
        "exchange": {
            "enum": list(_EXCHANGES),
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


def _missing_row(plan, extra):
    row = _row_schema(
        plan,
        {
            **extra,
            "ref": {**_TEXT, "description": _REF_HELP},
            "missing": {
                **_TEXT,
                "description": "只照录原文中的缺量标记或片段，例如 -。",
            },
        },
    )
    row["properties"]["reason"] = {
        **_TEXT,
        "description": "可选。另写缺量原因，不拼入 missing。",
    }
    return row


def _input_schema(receipts):
    return {
        "type": "object",
        "required": ["name"],
        "if": {
            "not": {
                "anyOf": [{"required": ["item_id"]}, {"required": ["calculation_id"]}]
            }
        },
        "then": {"required": ["quantity", "unit"]},
        "properties": {
            "name": {
                **_TEXT,
                "description": "公式变量名用 a、x_1 等，不能含点号或中文。跨行原编号填 item_id。",
            },
            "quantity": {"type": "number"},
            "unit": _TEXT,
            "ref": {**_TEXT, "description": _REF_HELP},
            "observation": {
                **_TEXT,
                "description": "同行原始读数字段名。",
            },
            "item_id": {
                **_TEXT,
                "description": "已登记的 known 行只填 name 和 item_id，沿用本稿数值与单位。",
            },
            **({"calculation_id": _CALC_ID} if receipts else {}),
        },
        "not": {"required": ["observation", "item_id"]},
        "additionalProperties": False,
    }


def _derived_row(plan, extra, receipts):
    row = _row_schema(
        plan,
        {
            **extra,
            "unit": {**_TEXT, "description": "结果单位，无量纲填 1。"},
            "formula": {
                **_TEXT,
                "description": "用 inputs 中的全部变量列式，支持 + - * / 和括号。",
            },
            "inputs": {
                "type": "array",
                "minItems": 1,
                "items": _input_schema(receipts),
            },
        },
    )
    row["properties"].update(
        quantity={
            "type": "number",
            "description": "留空由公式计算。填写时须与计算结果一致。",
        },
        ref={**_TEXT, "description": "各输入均已引用时可省略。" + _REF_HELP},
    )
    return row


def descriptors(control_spec, *, receipts=False, convert=False):
    """Advertise only the narrow actions this role is allowed to call."""
    plan = (control_spec.get("metadata") or {}).get("plan_fields") or {}
    flow_row = _row_schema(plan, {**_exchange(), **_reading()})
    observation_row = _row_schema(plan, {"basis": _TEXT, **_exchange(), **_reading()})
    parameter_row = _row_schema(plan, {"basis": _TEXT, **_reading()})
    if convert:
        for schema in (flow_row, observation_row, parameter_row):
            schema["properties"]["to_unit"] = {
                **_TEXT,
                "description": "需要换算时在本行填目标单位。value 和 unit 照录原件，无需另增一行。",
            }
    missing_flow = _missing_row(plan, _exchange())
    missing_observation = _missing_row(plan, {"basis": _TEXT, **_exchange()})
    missing_parameter = _missing_row(plan, {"basis": _TEXT})
    grouped_total = _object(
        {
            **_identity(),
            **_exchange(),
            **_reading(),
            "map_as": _MAP_AS,
            **_scenario_field(plan),
        }
    )
    grouped_subtotal = _object(
        {
            **_identity(),
            **_exchange(),
            **_reading(),
            "map_as": _MAP_AS,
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
    derived_flow = _derived_row(plan, _exchange(), receipts)
    derived_observation = _derived_row(plan, {"basis": _TEXT, **_exchange()}, receipts)
    derived_parameter = _derived_row(plan, {"basis": _TEXT}, receipts)
    tools = {
        "set_summary": (
            "非空稿按委托的计量基准写入参考流。覆盖情况和缺口只看范围内的资料。",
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
            "批量登记原件直接流。value 和 unit 照录原件。",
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
            "缺量流的 missing 只照录原文标记，解释另填 reason。",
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
            "仅在原件列出汇总值时同时登记汇总和直属分项。计算得到的汇总按推算登记后按 ID 分组。",
            _object(
                {
                    "total": grouped_total,
                    "components": _rows(component_row),
                }
            ),
        ),
        "add_grouped_subtotal": (
            "原件列出的小计及其直属分项。parent_id 指向其他已有 total 行，无上级时用最上层汇总。",
            _object(
                {
                    "total": grouped_subtotal,
                    "components": _rows(component_row),
                }
            ),
        ),
        "group_items": (
            "直接用已登记行 ID 分组。汇总可为原始值、推算或已采用的计算结果。保留已有上级。",
            _object(
                {
                    "total_id": _TEXT,
                    "component_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": _TEXT,
                        "uniqueItems": True,
                    },
                    "map_as": _MAP_AS,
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
                        "enum": [
                            "candidate",
                            "select",
                            "pending",
                            "proposed",
                            "adopted",
                            "rejected",
                        ],
                        "description": "候选用 candidate 保持原选择、select 采用新值、pending 待定。勘误仅 adopted 生效，保留原值。",
                    },
                    "selected": {
                        "type": ["string", "null"],
                        "pattern": "^E[1-9][0-9]*$",
                        "description": "采用本行已有编号，如 E2。待定填 null。",
                    },
                },
                required=["item_id", "reason"],
            )
            | {
                "if": {"required": ["selected"]},
                "then": {
                    "properties": {"ref": False, "value": False, "decision": False}
                },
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
            "已有计算结果时用本轮 calculation_id 登记流，自动带入数值、单位、公式和输入。",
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
        "手工推算流。传 formula 和 inputs，已有行只需 name 与 item_id。已有结果回执时直接采用回执。",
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
            if re.fullmatch(r"[\d.,+−eE\-\s]+", text) and not re.fullmatch(
                r"[-−]+", text.strip()
            ):
                raise ValueError("missing 违反约束：须照录说明缺量的原文，不能填数字。")
            source = _source(control, aliases, entry["ref"], "missing", text)
            reason = entry.get("reason", text)
            unsupported = dict(
                origin="unsupported",
                fields=["quantity"],
                actor=control.actor,
                reason=reason,
            )
            row.update(
                quantity=None,
                unit=None,
                state="unknown",
                reason=reason,
                trace=[source, unsupported],
            )
        else:
            source = _source(
                control,
                aliases,
                entry["ref"],
                "quantity",
                entry["value"],
                entry["unit"],
            )
            row.update(
                quantity=entry["value"],
                unit=entry["unit"],
                state="known",
                trace=[source],
            )
            if "to_unit" in entry and entry["to_unit"] != row["unit"]:
                amount, formula = converted(
                    _number(entry["value"]), entry["unit"], entry["to_unit"]
                )
                source["fields"] = ["original"]
                operand = dict(
                    name="value",
                    observation="original",
                    quantity=entry["value"],
                    unit=entry["unit"],
                )
                row["trace"].append(
                    dict(
                        origin="derived",
                        fields=["quantity"],
                        actor=control.actor,
                        ref=source["ref"],
                        formula=formula,
                        inputs=[operand],
                    )
                )
                row.update(
                    quantity=_precision(amount, None)["quantity"], unit=entry["to_unit"]
                )
        return row
    except ValueError as exc:
        if index is None:
            raise
        _row_error(index, item_id, str(exc))


def _prepare_receipt_row(control, entry, *, role):
    plan = _plan(control)
    receipt = entry["calculation_id"]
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


def _resolved_inputs(control, aliases, entry, rows):
    by_id = {row["id"]: row for row in rows}
    can_read = "read_receipt" in control.spec["agents"][control.actor]["controls"]
    resolved = []
    variables = {}
    for index, item in enumerate(entry["inputs"]):
        current = dict(item)
        name = current["name"]
        if name in variables:
            raise ValueError(f"inputs[{index}] 违反约束：变量名 {name} 重复。")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(
                f"inputs[{index}].name 请用 a、x_1 等变量名，原始编号写在 item_id。"
            )
        if "ref" in current:
            current["ref"] = _derived_ref(control, aliases, current["ref"])
        if "observation" in current and "item_id" in current:
            raise ValueError(
                f"inputs[{index}] 违反约束：同行原始读数用 observation，跨行引用用 item_id，不能同时填写。"
            )
        if key := current.get("item_id"):
            row = by_id.get(key)
            if not row or row["state"] != "known":
                raise ValueError(
                    f"inputs[{index}].item_id={key} 须指向已登记的 known 行。"
                )
            adopted = next(
                (t["calculation_id"] for t in row["trace"] if "calculation_id" in t),
                None,
            )
            if "calculation_id" in current and current["calculation_id"] != adopted:
                raise ValueError(
                    f"inputs[{index}] 引用行未采用此计算回执。只传 name 和 item_id 即可。"
                )
            if adopted:
                current["calculation_id"] = adopted
            else:
                current.setdefault("quantity", row["quantity"])
                current.setdefault("unit", row["unit"])
        if receipt := current.get("calculation_id"):
            if not can_read:
                raise PermissionError("当前角色无权限。")
            value, unit = _read(
                calculations.directory(control.project, control.spec["run_id"]), receipt
            )
            if (
                current.setdefault("quantity", _quantity(value)) != _quantity(value)
                or current.setdefault("unit", unit) != unit
            ):
                raise ValueError(
                    f"inputs[{index}] 数量或单位与回执不符，只需引用编号。"
                )
            variables[name] = value
        else:
            variables[name] = _number(current["quantity"])
        resolved.append(current)
    return resolved, variables


def _check_formula(formula, variables, quantity):
    try:
        value, named = _evaluate(formula.strip(), variables)
        if variables and not named:
            raise ValueError("formula 未使用 inputs，请用变量名列式。")
        expected = _precision(value, None)["quantity"]
    except ZeroDivisionError:
        raise ValueError("formula 违反约束：分母为零，请检查输入值。") from None
    except CalculationError as exc:
        raise ValueError(f"formula 违反约束：{exc}") from exc
    if quantity is not None and quantity != expected:
        raise ValueError(
            f"quantity 与公式结果 {expected} 不一致，请核对公式和输入，结果可省略。"
        )
    return expected


def _prepare_derived_row(control, aliases, entry, rows, *, role):
    plan = _plan(control)
    inputs, variables = _resolved_inputs(control, aliases, entry, rows)
    formula = entry["formula"].strip().removeprefix("=").strip()
    quantity = _check_formula(formula, variables, entry.get("quantity"))
    if "ref" in entry:
        ref = _derived_ref(control, aliases, entry["ref"])
    elif all(
        i.get("ref") or i.get("item_id") or i.get("calculation_id") for i in inputs
    ):
        # The inputs identify all operands, without asserting a source for a computed total.
        first = inputs[0]
        ref = (
            first.get("ref")
            or first.get("calculation_id")
            or f"item:{first['item_id']}"
        )
    else:
        raise ValueError(
            "缺少推算依据。请填写 ref 或为每个输入提供原件或已登记的引用。"
        )
    row = {
        "id": entry["id"],
        "role": role,
        "flow": entry["flow"],
        "process": entry["process"],
        "kind": entry["kind"],
        "scenario": _scenario(entry, plan),
        "quantity": quantity,
        "unit": entry["unit"],
        "state": "known",
        "trace": [
            dict(
                origin="derived",
                actor=control.actor,
                fields=["quantity"],
                ref=ref,
                formula=formula,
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
                hint = (
                    "已登记的行可按 ID 分组，勿重复提交原值。"
                    if row["role"] in {"total", "component"}
                    else ""
                )
                _row_error(index, key, "id 违反约束：该行已存在且内容不同。" + hint)
            continue
        if any(dict(r, id=key) == row for r in rows):
            _row_error(index, key, "违反约束：与已登记读数重复。")
        rows.append(row)
        patch.append(dict(op="add", path="/data/items/-", value=row))
    return patch, submitted


def _locate_issue(path, rows, submitted, *, grouped=False):
    match = re.match(r"/data/items/(\d+)", path)
    if not match:
        return path, None
    index = int(match[1])
    if index >= len(rows):
        return path, None
    row = rows[index]
    item_id = row["id"]
    submitted_ids = [item["id"] for item in submitted]
    if item_id in submitted_ids:
        pos = submitted_ids.index(item_id)
        label = f"rows[{pos}]"
        if grouped:
            label = "total" if pos == 0 else f"components[{pos - 1}]"
        return f"{label} (id={item_id})" + path[match.end() :], row
    return f"id={item_id}" + path[match.end() :], row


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
    checked_rows = rows
    if not issues:
        # Literal evidence paths index this batch, while validate and collect
        # index the whole draft. Resolve each path against its own document.
        checked_rows = submitted or rows
        issues = cell_evidence.check_cells(
            control.project,
            dict(type="foreground@5", data={"items": checked_rows}),
            control.spec["metadata"],
            strict_lines=True,
        )
    if issues:
        problem = issues[0]
        grouped = (
            submitted is not rows
            and len(submitted) > 1
            and submitted[0]["role"] == "total"
        )
        path, bad = _locate_issue(
            problem["path"], checked_rows, submitted, grouped=grouped
        )
        hint = ""
        if bad and problem["code"] in {"text_evidence", "cell_evidence"}:
            if bad["state"] == "unknown" and "selection" not in bad:
                hint = "missing 只填原文标记，解释另写 reason。"
            elif bad["role"] == "total":
                hint = "原件未列合计时，用输入与公式或回执登记推算，再按 ID 分组。"
        raise ValueError(f"{path} {problem['message']}{hint}")


def _commit(control, patch, *, item_id=None, remove_id=None):
    unchanged = {
        "ok": True,
        "revision": control.revision,
        "unchanged": True,
        "message": "内容已保存，无需重复写入。",
    }
    if not patch:
        return unchanged
    updated = control.project.edit(
        control.spec["key"],
        control.spec["owner"],
        control.revision,
        patch,
        control.actor,
        skip_unchanged=True,
        edit_schema=control.spec["schema"],
        item_id=item_id,
        remove_id=remove_id,
    )
    if updated["revision"] == control.revision:
        return unchanged
    control.revision = updated["revision"]
    return {"ok": True, "revision": control.revision}


def _add_prepared(control, prepared, *, receipts=False, current=None):
    if current is None:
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
    patch = schema_fields.plan_edit(
        control.spec["schema"], current["data"], {"fields": fields}
    )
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
    patch = schema_fields.plan_edit(
        control.spec["schema"], current["data"], {"fields": fields}
    )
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
        if total["parent_id"] == parent["id"]:
            raise ValueError(
                "total.parent_id 不能指向自身。无上级时按独立汇总登记，计算值按推算登记。"
            )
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
    if total["role"] not in ("flow", "component", "total"):
        raise ValueError(f"total_id (id={total_id}) 违反约束：只有清单流能标为汇总。")
    total["role"] = "total"
    total["map_as"] = args["map_as"]
    patch = []
    index = {row["id"]: i for i, row in enumerate(rows)}
    patch.append(dict(op="replace", path=f"/data/items/{index[total_id]}", value=total))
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
    current = _require_revision(control)
    aliases = _aliases(control)
    role = {
        "add_derived_flow": "flow",
        "add_derived_observation": "observation",
        "add_derived_parameter": "parameter",
    }[name]
    try:
        row = _prepare_derived_row(
            control, aliases, args, current["data"]["data"]["items"], role=role
        )
    except PermissionError:
        return control.denied()
    receipts = any(item.get("calculation_id") for item in row["trace"][0]["inputs"])
    reply = _add_prepared(control, [row], receipts=receipts, current=current)
    return dict(reply, quantity=row["quantity"], unit=row["unit"])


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
        new = _source(
            control, aliases, args["ref"], "quantity", args["value"], row["unit"]
        )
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
    if item_id in foreground_selection.user_choices(
        metadata
    ) or item_id in metadata.get("selection_sources", {}):
        raise ValueError("请保留父版的候选读数，通过 selected 改选。")
    rows = current["data"]["data"]["items"]
    if not any(row["id"] == item_id for row in rows):
        raise ValueError(f"item_id 违反约束：清单中没有 id={item_id}。")
    for row in rows:
        if row.get("parent_id") == item_id:
            raise ValueError(f"item_id (id={item_id}) 违反约束：仍有分项指向该行。")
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
