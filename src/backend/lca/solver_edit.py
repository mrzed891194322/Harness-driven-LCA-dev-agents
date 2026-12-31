"""Adopt explicitly selected rows from a sealed solve_system record into one draft."""

from __future__ import annotations

from harness.tools.shared.control_openlca.system_receipts import SECTIONS, read_record

from . import calculations, output_evidence
from .contracts import initial_draft

_TEXT = {"type": "string", "pattern": r"\S"}
_LIST = {"type": "array", "items": _TEXT, "minItems": 1}
_ANALYSIS = ("conclusions", "limitations", "parameter_unit", "held_fixed")


def schema(*, analysis: bool = False) -> dict:
    target = {
        "type": "object",
        "properties": {
            "impact_id": _TEXT,
            "flow_id": _TEXT,
            "direction": {"enum": ["input", "output"]},
            "location_id": {"type": ["string", "null"], "pattern": r"\S"},
        },
        "oneOf": [
            {"required": ["flow_id", "direction"], "not": {"required": ["impact_id"]}},
            {"required": ["impact_id"], "maxProperties": 1},
        ],
        "additionalProperties": False,
    }
    properties = {
        "system_receipt_id": {"type": "string", "pattern": "^system_[0-9a-f]{24}$"},
        "coverage": {"enum": ["complete", "partial"]},
        "upstream": {
            **_LIST,
            "items": {"type": "string", "pattern": r"^[^#\s]+#\S.*$"},
        },
        "gaps": {"type": "array", "items": _TEXT},
        "evidence": _LIST,
        "targets": {
            "type": "array",
            "items": target,
            "minItems": 1,
            "uniqueItems": True,
        },
        "replace": {"type": "boolean"},
    }
    required = ["system_receipt_id", "coverage", "upstream"]
    if analysis:
        properties["targets"]["maxItems"] = 1
        properties.update(
            conclusions=_LIST,
            limitations=_LIST,
            parameter_unit=_TEXT,
            held_fixed=_TEXT,
        )
        required.extend(("conclusions", "limitations"))
        hint = "采用本轮求解回执，自动填入数值、占比和引用。单一贡献目标省略 targets，多目标选一个。"
    else:
        properties["provenance"] = _TEXT
        required.extend(("targets", "evidence", "provenance"))
        hint = "从本轮求解回执选环境流或指标，provenance 说明模型来源与边界。"
    return {
        "type": "object",
        "description": hint + "确认覆盖已有结果和说明才传 replace=true。",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _upstream(spec, payload):
    from .control import source_catalog

    aliases = {s["alias"]: s["id"] for s in source_catalog(spec)}
    allowed = {*spec["metadata"]["source_ids"], payload["system_receipt_id"]}
    if spec["metadata"].get("has_notes"):
        allowed.add("notes")
    refs = []
    for ref in payload["upstream"]:
        source, location = ref.split("#", 1)
        source = aliases.get(source, source)
        if source not in allowed:
            raise ValueError("请使用本轮已绑定资料、研究说明或所选求解回执。")
        refs.append(source + "#" + location)
    return refs


def _single_target(record):
    """Reuse the one target explicitly requested at solve time, never a preview row."""
    checks = record.get("contribution_checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("回执缺少贡献目标，请核对求解时的 flow_ids 或 impact_ids。")
    if len(checks) != 1:
        raise ValueError("请在 targets 中选一个已求解的贡献目标。")
    check = checks[0]
    if check["kind"] == "inventory" and check.get("direction") in ("input", "output"):
        return dict(
            flow_id=check["target_id"],
            direction=check["direction"],
            location_id=check.get("location_id"),
        )
    if check["kind"] == "impact":
        return dict(impact_id=check["target_id"])
    raise ValueError("回执目标缺少类型或方向，请核对贡献目标。")


def _selected(record, targets):
    """Use full table indices even for a filtered target or a distant page."""
    selected = {}
    for target in targets:
        section = "impacts" if "impact_id" in target else "inventory"
        hits = [
            (i, row)
            for i, row in enumerate(record[section])
            if all(row.get(k) == v for k, v in target.items())
        ]
        if len(hits) != 1:
            raise ValueError(
                "回执中目标不存在或不唯一，请核对 ID、方向与 location_id。"
            )
        index, row = hits[0]
        path = f"{section}/{index}"
        if path in selected:
            raise ValueError("请勿重复选择同一项结果。")
        selected[path] = row
    return selected


def _value(record, path, row, field="quantity"):
    return {
        "quantity": row[field],
        "unit": row["unit"],
        "ref": f"{record['system_receipt_id']}#/{path}",
    }


def _system(record, selected, payload, plan):
    if "provenance" not in payload or any(k in payload for k in _ANALYSIS):
        raise ValueError("请提供模型来源与边界 provenance，并移除分析专用字段。")
    inventory, impacts = [], []
    for path, row in selected.items():
        total = _value(record, path, row)
        if "flow_id" in row:
            inventory.append(
                dict(
                    id=f"F{len(inventory) + 1}",
                    flow=row["name"],
                    flow_id=row["flow_id"],
                    direction=row["direction"],
                    compartment=row["compartment"],
                    location_id=row.get("location_id"),
                    parts=[],
                    source="openlca",
                    total=total,
                )
            )
        else:
            impacts.append(
                dict(
                    id=f"I{len(impacts) + 1}",
                    name=row["name"],
                    impact_id=row["impact_id"],
                    method=record["impact_method_name"],
                    source="openlca",
                    total=total,
                )
            )
    if plan["purpose"] == "assembly" or (plan["purpose"] == "inventory" and impacts):
        raise ValueError("所选求解结果超出本轮建模或清单计划。")
    return dict(
        provenance=payload["provenance"],
        stage="lcia" if impacts else "lci",
        inventory=inventory,
        impacts=impacts,
    )


def _calculate(folder, expression, unit, value, total):
    from harness.tools.calculation.main import evaluate_record

    rec = evaluate_record(
        folder,
        dict(
            expression=expression,
            unit=unit,
            inputs=[dict(name="v", **value), dict(name="t", **total)],
        ),
    )
    return {
        "quantity": rec["quantity"],
        "unit": rec["unit"],
        "ref": value["ref"],
        "calculation": {k: rec[k] for k in ("calculation_id", "formula", "inputs")},
    }


def _percentage(folder, key, expression, value, total):
    if not total["quantity"]:
        return {key + "_pct": None}
    result = _calculate(folder, expression, "%", value, total)
    return {
        key + "_pct": result["quantity"],
        key + "_calculation": result["calculation"],
    }


def _analysis(record, selected, payload, plan, folder):
    if len(selected) != 1 or "provenance" in payload:
        raise ValueError("分析只选一个环境流或影响指标，移除系统专用的 provenance。")
    if "conclusions" not in payload or "limitations" not in payload:
        raise ValueError("请说明分析结论 conclusions 与适用限制 limitations。")
    ((path, row),) = selected.items()
    total = _value(record, path, row)
    metric: dict[str, object]
    if "flow_id" in row:
        metric = dict(
            kind="elementary",
            target_id=row["flow_id"],
            direction=row["direction"],
            location_id=row.get("location_id"),
            method="openLCA LCI · " + (row["compartment"] or row["direction"]),
        )
    else:
        metric = dict(
            kind="impact",
            target_id=row["impact_id"],
            method=record["impact_method_name"],
        )
    metric.update(label=row["name"], total=total)

    def matching(section):
        return [
            (i, r)
            for i, r in enumerate(record[section])
            if r["kind"] == ("inventory" if "flow_id" in row else "impact")
            and r["target_id"] == metric["target_id"]
            and r.get("direction") == metric.get("direction")
            and r.get("location_id") == metric.get("location_id")
        ]

    direct = plan["scope"] in ("contribution", "both")
    sensitivity = plan["scope"] in ("sensitivity", "both")
    rows = matching("contributions") if direct else []
    cases = matching("scenarios") if sensitivity else []
    if direct:
        checks = matching("contribution_checks")
        if (
            len(checks) != 1
            or checks[0][1]["count"] != len(rows)
            or checks[0][1]["quantity"] != total["quantity"]
            or checks[0][1]["unit"] != total["unit"]
            or any(r["unit"] != total["unit"] for _, r in rows)
        ):
            raise ValueError("本轮回执缺少该目标的可核直接贡献。")
    if not sensitivity and ("parameter_unit" in payload or "held_fixed" in payload):
        raise ValueError("本轮仅分析贡献，请移除参数单位与固定条件。")
    if cases:
        if (
            len(cases) != 1
            or not record["parameter"]
            or cases[0][1]["baseline"] != total["quantity"]
            or cases[0][1]["unit"] != total["unit"]
        ):
            raise ValueError("本轮回执中的参数或情景基准不匹配。")
        if "parameter_unit" not in payload or "held_fixed" not in payload:
            raise ValueError("请补充参数单位 parameter_unit 与固定条件 held_fixed。")
    elif sensitivity and (
        payload["coverage"] == "complete"
        or "parameter_unit" in payload
        or "held_fixed" in payload
        or not rows
    ):
        raise ValueError("本轮回执缺少该目标的双向参数重算结果。")
    contributions, scenarios = [], []
    for i, r in rows:
        amount = _value(record, f"contributions/{i}", r)
        contributions.append(
            dict(
                id=f"P{i + 1}",
                label=r["name"],
                process_id=r["process_id"],
                flow_id=r["flow_id"],
                amount=amount,
                reason="过程直接贡献",
                **_percentage(folder, "share", "v/t*100", amount, total),
            )
        )
    for i, case in cases:
        param = record["parameter"]
        for variant in ("low", "high"):
            result = _value(record, f"scenarios/{i}/{variant}", case, variant)
            before, after = (
                dict(
                    quantity=param[k],
                    unit=payload["parameter_unit"],
                    ref=f"{record['system_receipt_id']}#/parameter/{k}",
                )
                for k in ("baseline", variant)
            )
            scenarios.append(
                dict(
                    id=variant,
                    variant=variant,
                    parameter=param["name"],
                    before=before,
                    after=after,
                    held_fixed=payload["held_fixed"],
                    result=result,
                    basis="openlca",
                    delta=_calculate(folder, "v-t", total["unit"], result, total),
                    **_percentage(folder, "relative", "(v-t)/t*100", result, total),
                )
            )
    return dict(
        metric=metric,
        contributions=contributions,
        scenarios=scenarios,
        conclusions=payload["conclusions"],
        limitations=payload["limitations"],
    )


def write(control, payload) -> dict:
    """Control checks all grants and the argument schema before dispatch."""
    spec, project = control.spec, control.project
    key, run = spec["key"], spec["run_id"]
    current = project.read(key)
    if control.revision != current["revision"]:
        raise ValueError("请先用 read() 核对主稿最新修订。")
    draft = current["data"]
    contract = spec["schema"]["properties"]["type"]["const"]
    plan = spec["metadata"]["plan_fields"]
    if (
        contract not in ("system_lci@1", "impact_analysis@1")
        or draft.get("type") != contract
        or draft.get("context") != plan
    ):
        raise ValueError("请核对本轮主稿类型与计划字段。")
    if bool(payload.get("gaps")) != (payload["coverage"] == "partial"):
        raise ValueError("部分结果须注明缺口 gaps，完整结果不应有缺口。")
    blank = initial_draft(spec["schema"])
    if not payload.get("replace") and any(
        v != blank.get(k)
        for k, v in draft.items()
        if k not in ("context", "processes", "data")
    ):
        raise ValueError(
            "已有结果或说明。请先核对，确认替换整组结果和说明时传 replace=true。"
        )
    upstream = _upstream(spec, payload)
    record = read_record(
        output_evidence.directory(project, run), payload["system_receipt_id"]
    )
    if (
        record["operation"] != "solve_system"
        or record.get("resource_released") is not True
        or any(len(record[s]) != record["counts"][s] for s in SECTIONS)
    ):
        raise ValueError("请使用本轮完整的 solve_system 求解回执。")
    targets = payload.get("targets")
    if targets is None and contract == "impact_analysis@1":
        targets = [_single_target(record)]
    selected = _selected(record, targets)
    updates = {
        "solver": {
            k: record[k]
            for k in (
                "system_receipt_id",
                "product_system_id",
                "amount",
                "unit",
                "impact_method_id",
            )
        },
        "coverage": payload["coverage"],
        "gaps": payload.get("gaps", []),
        "upstream": upstream,
        "evidence": payload.get("evidence")
        or [f"{record['system_receipt_id']}#/{path}" for path in selected],
    }
    if contract == "system_lci@1":
        updates.update(_system(record, selected, payload, plan))
    else:
        updates.update(
            _analysis(
                record, selected, payload, plan, calculations.directory(project, run)
            )
        )
    errors = control.validate({**draft, **updates})
    if errors:
        return {"ok": False, "errors": errors}
    patch = [{"op": "add", "path": "/" + k, "value": v} for k, v in updates.items()]
    updated = project.edit(key, spec["owner"], control.revision, patch, control.actor)
    control.revision = updated["revision"]
    return {"ok": True, "revision": control.revision}
