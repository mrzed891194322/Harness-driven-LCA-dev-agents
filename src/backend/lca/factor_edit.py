"""Build a factor estimate from explicitly chosen evidence, never from a file format."""

from __future__ import annotations

from copy import deepcopy
from functools import partial
from unicodedata import normalize

from . import calculations, cell_evidence
from .contracts import initial_draft

_TEXT = {"type": "string", "pattern": r"\S"}
_NUMBER = {"type": "number"}
_UNIT = {**_TEXT, "maxLength": 40}
_REF = {"type": "string", "pattern": r"^[^#\s]+#\S.*$", "maxLength": 160}
_NOTES = {"type": "array", "items": _TEXT}


def _object(required, **properties):
    return {
        "type": "object",
        "properties": properties,
        "required": required.split(),
        "additionalProperties": False,
    }


def schema() -> dict:
    item = _object(
        "id activity unit factor factor_unit",
        id={**_TEXT, "description": "沿用原编号，名称另填 label。"},
        ref={
            **_REF,
            "description": "活动量和基准因子同一出处时，只填 ref。分开时填 activity_ref 和 factor_ref。",
        },
        label=_TEXT,
        reason=_TEXT,
        activity=_NUMBER,
        unit=_UNIT,
        activity_ref=_REF,
        factor=_NUMBER,
        factor_unit={
            **_UNIT,
            "description": "指标单位/活动量单位，须已对齐，不自动换算。",
        },
        factor_ref=_REF,
    )
    excluded = _object("id reason ref", id=_TEXT, reason=_TEXT, ref=_REF)
    scenario = _object(
        "id changed_id changed_field ref",
        id=_TEXT,
        changed_id=_TEXT,
        changed_field={"enum": ["activity", "factor"]},
        after=_NUMBER,
        change_pct={**_NUMBER, "description": "相对基准的有符号百分数，如 -10。"},
        ref={**_REF, "description": "变化量或替代值的出处。"},
    )
    scenario["oneOf"] = [{"required": ["after"]}, {"required": ["change_pct"]}]
    return {
        "description": (
            "根据已核实的活动量和因子整稿写入。引用 S1#位置 或完整编号#位置。"
            "excluded 列出缺项，无缺项传 []。各情景独立改变一项，after 和 change_pct 二选一。"
            "已有内容须确认 replace=true。"
        ),
        **_object(
            "unit method items excluded",
            unit=_UNIT,
            method=_TEXT,
            items={"type": "array", "items": item, "minItems": 1},
            excluded={"type": "array", "items": excluded},
            scenarios={"type": "array", "items": scenario},
            gaps={
                **_NOTES,
                "description": "其他计划缺口。缺少活动量或因子请列入 excluded。",
            },
            evidence=_NOTES,
            conclusions=_NOTES,
            limitations=_NOTES,
            replace={"type": "boolean"},
        ),
    }


def _check_units(row, target):
    """Simple ratios only. The submitted quantities must already be comparable."""

    def compact(unit):
        return "".join(normalize("NFKC", unit).split())

    activity = compact(row["unit"])
    factor = compact(row["factor_unit"])
    target = compact(target)
    numerator, _, denominator = factor.rpartition("/")
    if not denominator or not numerator:
        if activity == "1":
            numerator, denominator = factor, "1"
        elif factor == "1":
            numerator, denominator = activity, activity
    denominator = denominator.removeprefix("(").removesuffix(")")
    if activity == denominator and (
        target == numerator or target.startswith(numerator + "/")
    ):
        return
    # Permit the same functional basis on activity and result, e.g. kg/item × L/kg.
    if (
        activity.startswith(denominator + "/")
        and target == numerator + activity[len(denominator) :]
    ):
        return
    raise ValueError(f"{row['id']} 的活动量、因子和结果单位不匹配，请先统一口径。")


def _prepare(spec, data):
    """Resolve aliases and reject invalid scopes before issuing calculation receipts."""
    from .control import source_catalog

    aliases = {s["alias"]: s["id"] for s in source_catalog(spec)}
    sources = set(spec["metadata"]["source_ids"])
    if spec["metadata"].get("has_notes"):
        sources.add("notes")
    refs = {}
    included = {row["id"] for row in data["items"]}
    rows = data["items"] + data["excluded"]
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("已覆盖项和缺项的 ID 不能重复或重叠。")
    scenarios = data.get("scenarios", [])
    if len({s["id"] for s in scenarios}) != len(scenarios):
        raise ValueError("情景 ID 不能重复。")
    if any(s["changed_id"] not in included for s in scenarios):
        raise ValueError("changed_id 须指向有活动量和因子的已覆盖项。")
    data["unit"] = data["unit"].strip()
    for i, item in enumerate(data["items"]):
        if "ref" in item:
            if "activity_ref" in item or "factor_ref" in item:
                raise ValueError(f"items[{i}] 同一出处只传 ref，分开引用请删掉 ref。")
            item["activity_ref"] = item["factor_ref"] = item.pop("ref")
        elif "activity_ref" not in item or "factor_ref" not in item:
            raise ValueError(
                f"items[{i}] (id={item['id']}) 缺少出处：活动量与因子同一出处请传 ref='S1#L2'；"
                "不同出处请同时传 activity_ref 和 factor_ref。"
            )
        item["unit"] = item["unit"].strip()
        item["factor_unit"] = item["factor_unit"].strip()
        _check_units(item, data["unit"])
    for row in rows + scenarios:
        for key in ("activity_ref", "factor_ref", "ref"):
            if key not in row:
                continue
            source, location = row[key].split("#", 1)
            source = aliases.get(source, source)
            if source not in sources:
                raise ValueError(f"{row['id']} 的 {key} 未绑定本轮资料。")
            ref = source + "#" + location
            if len(ref) > 160:
                raise ValueError("计算依据展开完整编号后超过 160 字符，请缩短位置。")
            row[key] = ref
            refs[ref] = None
    return list(refs)


def _value(quantity, unit, ref):
    return {"quantity": quantity, "unit": unit, "ref": ref}


def _calculate(folder, expression, unit, ref, **values):
    from harness.tools.calculation.main import evaluate_record

    # Intermediate values are read at their exact precision from the run.
    inputs = []
    for name, value in values.items():
        if "calculation" in value:
            value = {"calculation_id": value["calculation"]["calculation_id"]}
        inputs.append({"name": name, **value})
    record = evaluate_record(
        folder, {"expression": expression, "unit": unit, "inputs": inputs}
    )
    return {
        **_value(record["quantity"], record["unit"], ref),
        "calculation": {k: record[k] for k in ("calculation_id", "formula", "inputs")},
    }


def _sum(calc, values):
    # The calculation service accepts up to 32 operands. Do not use external IDs
    # as variable names, even when they happen to be legal identifiers.
    while len(values) > 1:
        totals = []
        for i in range(0, len(values), 32):
            group = {f"v{j}": v for j, v in enumerate(values[i : i + 32])}
            totals.append(
                calc("+".join(group), values[i]["unit"], values[i]["ref"], **group)
            )
        values = totals
    return values[0]


def _percentage(calc, name, amount, base, subtotal):
    if subtotal or not base["quantity"]:
        return {name + "_pct": None}
    value = calc("part/total*100", "%", amount["ref"], part=amount, total=base)
    return {
        name + "_pct": value["quantity"],
        name + "_calculation": value["calculation"],
    }


def _scenario(calc, change, row, base, subtotal):
    field = change["changed_field"]
    before = row[field]
    other = row["activity" if field == "factor" else "factor"]
    ref = change["ref"]
    if "after" in change:
        after = _value(change["after"], before["unit"], ref)
    else:
        after = calc(
            "before*(1+pct/100)",
            before["unit"],
            ref,
            before=before,
            pct=_value(change["change_pct"], "%", ref),
        )
    result = calc(
        "base-old+new*other",
        base["unit"],
        ref,
        base=base,
        old=row["amount"],
        new=after,
        other=other,
    )
    delta = calc("result-base", base["unit"], ref, result=result, base=base)
    return {
        "id": change["id"],
        "changed_id": row["id"],
        "changed_field": field,
        "parameter": row["label"] + ("因子" if field == "factor" else "活动量"),
        "before": before,
        "after": after,
        "result": result,
        "delta": delta,
        "held_fixed": "其余活动量和因子、覆盖范围及基准不变。",
        "basis": "recomputed",
        **({"scope": "subtotal"} if subtotal else {}),
        **_percentage(calc, "relative", delta, base, subtotal),
    }


def _build(doc, data, calc):
    items = {}
    for row in data["items"]:
        activity = _value(row["activity"], row["unit"], row["activity_ref"])
        factor = _value(row["factor"], row["factor_unit"], row["factor_ref"])
        items[row["id"]] = {
            "id": row["id"],
            "label": row.get("label", row["id"]),
            "activity": activity,
            "factor": factor,
            "amount": calc(
                "activity*factor",
                data["unit"],
                factor["ref"],
                activity=activity,
                factor=factor,
            ),
            "reason": row.get("reason", data["method"]),
        }
    base = _sum(calc, [row["amount"] for row in items.values()])
    missing = data["excluded"]
    metric = {
        "kind": "factor_estimate",
        "label": doc["context"]["metric"],
        "method": data["method"],
    }
    if missing:
        metric["subtotal"] = base
        metric["subtotal_scope"] = {
            "included": list(items),
            "excluded": [m["id"] for m in missing],
        }
        doc["limitations"].append("小计及绝对变化仅适用于同一覆盖范围。")
        doc["gaps"].extend(f"{m['id']}（{m['ref']}）{m['reason']}" for m in missing)
    else:
        metric["total"] = base
    doc["metric"] = metric
    doc["evidence"] = [data["method"]]
    for row in items.values():
        row.update(_percentage(calc, "share", row["amount"], base, missing))
        doc["contributions"].append(row)
    for s in data.get("scenarios", []):
        doc["scenarios"].append(
            _scenario(calc, s, items[s["changed_id"]], base, missing)
        )
    if not doc["scenarios"] and doc["context"]["scope"] in ("both", "sensitivity"):
        doc["gaps"].append("尚无可报告的独立敏感性情景。")
    for key in ("gaps", "evidence", "conclusions", "limitations"):
        doc[key].extend(data.get(key, []))
    doc["coverage"] = "partial" if doc["gaps"] else "complete"


def write(control, payload) -> dict:
    """The control dispatcher binds the actor's read, edit and evaluation grants."""
    spec = control.spec
    current = control.project.read(spec["key"])
    if control.revision is None or current["revision"] != control.revision:
        raise ValueError("请先用 read() 读取最新主稿。")
    draft = current["data"]
    if "solver" in draft:
        raise ValueError("主稿已采用求解回执，不能改用因子估算。")
    doc = initial_draft(spec["schema"])
    doc["context"] = spec["metadata"]["plan_fields"]
    if (
        draft.get("type") != "impact_analysis@1"
        or draft.get("context") != doc["context"]
    ):
        raise ValueError("请核对本轮主稿类型与计划字段。")
    if draft != doc and not payload.get("replace"):
        raise ValueError(
            "主稿已有内容，确认整稿替换时请在 factor_analysis 对象内传 replace=true。"
        )
    data = deepcopy(payload)
    doc["upstream"] = _prepare(spec, data)
    errors = cell_evidence.check_factor_sources(
        control.project, spec["metadata"], data["items"], data.get("scenarios", [])
    )
    if errors:
        return {"ok": False, "errors": errors}
    folder = calculations.directory(control.project, spec["run_id"])
    _build(doc, data, partial(_calculate, folder))
    errors = control.validate(doc)
    if errors:
        return {"ok": False, "errors": errors}
    updated = control.project.edit(
        spec["key"],
        spec["owner"],
        control.revision,
        [{"op": "replace", "path": "", "value": doc}],
        control.actor,
    )
    control.revision = updated["revision"]
    return {"ok": True, "revision": control.revision}
