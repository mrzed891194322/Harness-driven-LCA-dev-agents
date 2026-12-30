"""Check explicit relationships in the two analysis outputs, never the input files.

The caller validates the JSON Schema and binds referenced receipts to the run.
An imported result is evidence, not a claim that this run executed a solver.
"""

from __future__ import annotations

import math
from collections import defaultdict


def _equal(a, b, *, pct=False):
    # Percentages can be reported to two decimal places. Keep quantities unrounded.
    return (
        a is not None
        and b is not None
        and math.isclose(a, b, rel_tol=1e-8, abs_tol=0.005 if pct else 1e-12)
    )


def _index(rows, path, error, key="id"):
    result = {}
    for i, row in enumerate(rows):
        if row[key] in result:
            error(f"{path}/{i}/{key}", "duplicate", "同一列表的标识不能重复。")
        result[row[key]] = row
    return result


def _flow_key(row):
    return (
        row.get("flow_id") or row["flow"],
        row["direction"],
        row.get("compartment"),
        row.get("location_id"),
    )


def _exchanges(data, error):
    """Return scaled direct exchanges by flow and process, without solving a model."""
    processes = _index(data["processes"], "/processes", error)
    rows = data["data"]["items"]
    exchanges = _index(rows, "/data/items", error)
    complete = data["coverage"] == "complete"
    scaled = {
        (_flow_key(f), f["total"]["unit"])
        for f in data["inventory"]
        if f["source"] == "scaled_exchanges"
    }
    demands = defaultdict(float)
    unresolved = set()
    amounts = defaultdict(lambda: defaultdict(float))
    scales = {}
    for i, proc in enumerate(data["processes"]):
        scale = proc.get("scale")
        if scale:
            if scale["unit"] != "1":
                error(f"/processes/{i}/scale", "unit", "过程倍率无量纲，单位填 1。")
            scales[proc["id"]] = scale["quantity"]
        elif complete and scaled:
            error(
                f"/processes/{i}/scale", "scale", "按过程缩放完整清单须提供各过程倍率。"
            )
    has_reference = False
    for i, row in enumerate(rows):
        path = f"/data/items/{i}"
        pid, kind, state = row["process"], row["kind"], row["state"]
        q = row["quantity"]
        if pid not in processes:
            error(path + "/process", "reference", "该交换所属过程未声明。")
            continue
        if kind in ("alternative", "internal"):
            if state != "excluded":
                error(path + "/state", "duplicate", "重复表示或内部回用须排除计量。")
        elif kind == "held" or state == "unknown":
            if complete:
                error(path, "coverage", "未核实的交换须列入缺口。")
        elif state != "known":
            error(path + "/state", "state", "计入交换需有确定数量。")
        if (kind == "internal") != (row["direction"] == "internal"):
            error(path + "/direction", "direction", "内部周转与方向不一致。")
        if "alternative_to" in row:
            other = exchanges.get(row["alternative_to"])
            if (
                kind != "alternative"
                or not other
                or other["process"] != pid
                or other["state"] != "known"
                or other["kind"] in ("held", "alternative", "internal")
                or other["direction"] != row["direction"]
            ):
                error(
                    path + "/alternative_to",
                    "reference",
                    "重复表示须指向同过程、同方向的实际计量行。",
                )
        if kind in ("reference", "link"):
            target = row["provider"] if kind == "link" else pid
            proc = processes.get(target)
            if not proc or (proc["product"], proc["unit"]) != (
                row["flow"],
                row["unit"],
            ):
                error(path, "reference", "核对参考产品、供方和单位，换算后再连接。")
            if kind == "reference":
                has_reference = True
                demands[pid] += q
            elif q is not None and pid in scales:
                demands[target] += q * scales[pid]
            else:
                # A missing input can affect this supplier, not every other balance.
                unresolved.add(target)
        if kind == "elementary" and state == "known":
            key = _flow_key(row), row["unit"]
            if pid in scales:
                amounts[key][pid] += q * scales[pid]
            elif key in scaled and not complete:
                error(path, "scale", "按过程缩放的直接环境流须有对应的过程倍率。")
    if not has_reference and (
        data["stage"] == "assembly" or scaled or (complete and rows)
    ):
        error("/data/items", "reference", "模型缺少最终参考需求。")
    for i, proc in enumerate(data["processes"]):
        pid = proc["id"]
        if pid not in scales or pid in unresolved or not rows:
            continue
        if pid not in demands and not complete:
            # A partial model may describe a process awaiting its connection.
            continue
        if not _equal(scales[pid] * proc["reference_quantity"], demands[pid]):
            error(
                f"/processes/{i}/scale",
                "balance",
                "缩放后的参考产出与最终需求及下游连接量之和不符。",
            )
    return amounts


def _engine_value(value, indexed, path, solver, error, section, column="quantity"):
    if solver is None:
        return
    index, expected = indexed or (None, {})
    key, _, location = value["ref"].partition("#")
    row = f"{section}/{index}"
    if (
        not expected
        or value["unit"] != expected["unit"]
        or not _equal(value["quantity"], expected[column])
        or key != solver["system_receipt_id"]
        or location.removeprefix("/") not in (row, f"{row}/{column}")
    ):
        error(path, "system", "核对本轮求解数量、单位和回执中的原表行号（从 0 起）。")


def _inventory(data, solver, error):
    amounts = _exchanges(data, error)
    inventory = data["inventory"]
    _index(inventory, "/inventory", error)
    _index(data["impacts"], "/impacts", error)
    seen = set()
    lookup = {
        (r["flow_id"], r["direction"], r.get("location_id")): (i, r)
        for i, r in enumerate((solver or {}).get("inventory", []))
    }
    for i, row in enumerate(inventory):
        path = f"/inventory/{i}"
        total = row["total"]
        key = _flow_key(row), total["unit"]
        if key in seen:
            error(path, "duplicate", "相同环境流、方向、介质、地点与单位请合并后列示。")
        seen.add(key)
        parts = _index(row["parts"], path + "/parts", error, "process")
        if parts and (
            any(p["value"]["unit"] != total["unit"] for p in parts.values())
            or not _equal(
                sum(p["value"]["quantity"] for p in parts.values()), total["quantity"]
            )
        ):
            error(path + "/parts", "sum", "分量单位及合计须与环境流总量相符。")
        if row["source"] == "scaled_exchanges":
            expected = amounts.get(key, {})
            if parts.keys() != expected.keys() or any(
                not _equal(p["value"]["quantity"], expected[pid])
                for pid, p in parts.items()
            ):
                error(
                    path + "/parts",
                    "scale",
                    "分量应等于同一过程相应直接交换量乘该过程倍率。",
                )
        if row["source"] != "openlca" and total["ref"].startswith("system_"):
            error(path + "/source", "system", "求解回执中的基本流须按 openlca 核对。")
        if row["source"] == "openlca":
            original = lookup.get(
                (row["flow_id"], row["direction"], row.get("location_id"))
            )
            _engine_value(total, original, path + "/total", solver, error, "inventory")
            if original and (
                row["flow"] != original[1]["name"]
                or row["compartment"] != original[1].get("compartment")
            ):
                error(path, "system", "基本流名称或介质与求解回执不符。")
            if parts:
                error(
                    path + "/parts",
                    "system",
                    "求解清单填流总量，过程分解在贡献分析中核对。",
                )
    if (
        data["coverage"] == "complete"
        and seen
        and amounts.keys() - seen
        and any(f["source"] == "scaled_exchanges" for f in inventory)
    ):
        error("/inventory", "coverage", "尚有已声明的直接环境流未进入清单。")
    impacts = {
        r["impact_id"]: (i, r) for i, r in enumerate((solver or {}).get("impacts", []))
    }
    adopted = set()
    for i, row in enumerate(data["impacts"]):
        if row["source"] != "openlca" and row["total"]["ref"].startswith("system_"):
            error(
                f"/impacts/{i}/source", "system", "求解回执中的指标须按 openlca 核对。"
            )
        if row["source"] == "openlca":
            path = f"/impacts/{i}"
            original = impacts.get(row["impact_id"])
            if row["impact_id"] in adopted or (
                original and row["name"] != original[1]["name"]
            ):
                error(path, "system", "影响指标重复或名称与求解回执不符。")
            adopted.add(row["impact_id"])
            _engine_value(
                row["total"], original, path + "/total", solver, error, "impacts"
            )


def _percentage(row, field, expected, path, error, required=True):
    calc = "share_calculation" if field == "share_pct" else "relative_calculation"
    if expected is None:
        if row[field] is not None or calc in row:
            error(
                path + "/" + field,
                "ratio",
                "缺少完整分母或基准为零时，百分数应留空，不附百分数回执。",
            )
    elif (row[field] is not None or required or calc in row) and not _equal(
        row[field], expected, pct=True
    ):
        error(path + "/" + field, "ratio", "百分数与基准及分子不符。")


def _factor_change(s, path, rows, base, error):
    """Check a declared single-row substitution against the same baseline."""
    row = rows.get(s["changed_id"])
    field = s["changed_field"]
    other = "activity" if field == "factor" else "factor"
    if not row or field not in row or other not in row:
        error(
            path + "/changed_id",
            "reference",
            "扰动须指向已覆盖且有活动量和因子的贡献项。",
        )
        return
    start = row[field]
    if start["unit"] != s["before"]["unit"] or not _equal(
        start["quantity"], s["before"]["quantity"]
    ):
        error(path + "/before", "baseline", "扰动原值须与基准贡献项的数量和单位一致。")
    delta = (s["after"]["quantity"] - start["quantity"]) * row[other]["quantity"]
    if not _equal(s["result"]["quantity"], base + delta):
        error(
            path + "/result",
            "change",
            "单项变化结果须从基准替换该项，其余已覆盖项固定。",
        )


def _analysis(data, solver, error):
    metric = data["metric"]
    total = metric.get("total")
    value = total or metric.get("subtotal")
    if not value:
        if data["coverage"] != "no_data":
            error(
                "/metric",
                "coverage",
                "有可核数量时给出总量或小计，完全无结果请用 no_data。",
            )
        return
    base, unit = value["quantity"], value["unit"]
    contributions, scenarios = data["contributions"], data["scenarios"]
    rows = _index(contributions, "/contributions", error)
    _index(scenarios, "/scenarios", error)
    complete = data["coverage"] == "complete"
    scope = metric.get("subtotal_scope")
    if scope and (
        (set(scope["included"]) & set(scope["excluded"]))
        or (rows and set(scope["included"]) != rows.keys())
    ):
        error(
            "/metric/subtotal_scope",
            "coverage",
            "已覆盖项与缺项须互斥，已列贡献时应与全部贡献 ID 一致。",
        )
    residual = metric.get("unallocated")
    if residual and residual["unit"] != unit:
        error("/metric/unallocated/unit", "unit", "未分解差额与基准单位须一致。")
    # A partial result may omit some direct contributors. Require a signed
    # residual only for an unreconciled whole without a verifiable solver split.
    if contributions and (not data.get("solver") or complete or residual):
        summed = math.fsum(c["amount"]["quantity"] for c in contributions)
        if not _equal(summed + (residual or {}).get("quantity", 0), base):
            message = (
                "部分分解与已知总量不符，请核对分项或用 metric.unallocated 列明未分解差额。"
                if total and not complete
                else "贡献合计与总量或已覆盖小计不一致。"
            )
            error("/contributions", "sum", message)
    for i, c in enumerate(contributions):
        path = f"/contributions/{i}"
        q = c["amount"]["quantity"]
        if c["amount"]["unit"] != unit:
            error(path + "/amount/unit", "unit", "贡献量与基准须采用同一单位。")
        if "activity" in c or "factor" in c or metric["kind"] == "factor_estimate":
            if not (
                "activity" in c
                and "factor" in c
                and _equal(c["activity"]["quantity"] * c["factor"]["quantity"], q)
            ):
                error(
                    path + "/amount", "factor", "请核对活动量、因子及两者相乘的结果。"
                )
        _percentage(
            c,
            "share_pct",
            q / base * 100 if total and base else None,
            path,
            error,
            complete,
        )
    baselines = {}
    for i, s in enumerate(scenarios):
        path = f"/scenarios/{i}"
        basis = (s["before"]["quantity"], s["before"]["unit"])
        key = (s["parameter"], s.get("changed_id"), s.get("changed_field"))
        if baselines.setdefault(key, basis) != basis:
            error(path + "/before", "baseline", "同一参数的独立情景须使用相同基准。")
        result = s["result"]["quantity"]
        if (
            s["before"]["unit"] != s["after"]["unit"]
            or s["result"]["unit"] != unit
            or s["delta"]["unit"] != unit
        ):
            error(path, "unit", "参数前后单位及基准、结果和变化量单位须分别一致。")
        if not _equal(s["delta"]["quantity"], result - base):
            error(path + "/delta", "change", "变化量应相对于同一基准计算。")
        if "changed_id" in s:
            _factor_change(s, path, rows, base, error)
        elif (
            not total
            and metric["kind"] == "factor_estimate"
            and s["basis"] == "recomputed"
        ):
            error(
                path,
                "reference",
                "重算因子小计情景须用 changed_id 与 changed_field 指定扰动的贡献项与字段。",
            )
        _percentage(
            s,
            "relative_pct",
            (result - base) / base * 100 if total and base else None,
            path,
            error,
        )
    if solver:
        _solver_analysis(data, solver, value, error)


def _solver_analysis(data, solver, value, error):
    m = data["metric"]
    elementary = m["kind"] == "elementary"
    kind = "inventory" if elementary else "impact"
    target = m.get("target_id")

    def matches(row):
        return (
            row["kind"],
            row["target_id"],
            row.get("direction"),
            row.get("location_id"),
        ) == (kind, target, m.get("direction"), m.get("location_id"))

    section = "inventory" if elementary else "impacts"
    original = next(
        (
            (i, r)
            for i, r in enumerate(solver[section])
            if r["flow_id" if elementary else "impact_id"] == target
            and (r.get("direction"), r.get("location_id"))
            == (m.get("direction"), m.get("location_id"))
        ),
        None,
    )
    if (
        m["kind"] == "factor_estimate"
        or "total" not in m
        or (original and original[1]["name"] != m["label"])
    ):
        error("/metric", "system", "求解指标名称和类型须与本轮回执匹配。")
    _engine_value(value, original, "/metric/total", solver, error, section)
    available = {
        (c["process_id"], c["flow_id"]): (i, c)
        for i, c in enumerate(solver["contributions"])
        if matches(c)
    }
    for i, c in enumerate(data["contributions"]):
        original = available.pop((c.get("process_id"), c.get("flow_id")), None)
        _engine_value(
            c["amount"],
            original,
            f"/contributions/{i}/amount",
            solver,
            error,
            "contributions",
        )
    if (
        data["coverage"] == "complete"
        and data["contributions"]
        and any(c["quantity"] for _, c in available.values())
    ):
        error("/contributions", "coverage", "完整分解尚缺回执中的非零贡献。")
    comparison = next(
        ((i, s) for i, s in enumerate(solver["scenarios"]) if matches(s)), None
    )
    param = solver.get("parameter")
    seen = set()
    for i, s in enumerate(data["scenarios"]):
        variant = s.get("variant")
        if (
            s["basis"] != "openlca"
            or not comparison
            or not param
            or variant in seen
            or not _equal(comparison[1]["baseline"], value["quantity"])
            or s["parameter"] != param["name"]
            or not _equal(s["before"]["quantity"], param["baseline"])
            or not _equal(s["after"]["quantity"], param[variant])
        ):
            error(f"/scenarios/{i}", "system", "核对回执中的扰动参数、基准和独立情景。")
            continue
        seen.add(variant)
        _engine_value(
            s["result"],
            comparison,
            f"/scenarios/{i}/result",
            solver,
            error,
            "scenarios",
            variant,
        )


def _check_output(data, meta, error):
    if "plan_fields" in meta and data["context"] != meta["plan_fields"]:
        error("/context", "plan", "交付范围和基准必须保留本轮计划。")
    declared = data.get("solver")
    if data["coverage"] == "no_data" and declared:
        error("/solver", "coverage", "无数据时不应采用求解结果。")
    if "source_ids" in meta:
        known = set(meta["source_ids"])
        if meta.get("has_notes"):
            known.add("notes")
        if declared:
            known.add(declared["system_receipt_id"])
        for i, ref in enumerate(data["upstream"]):
            if ref.split("#", 1)[0] not in known:
                error(
                    f"/upstream/{i}",
                    "reference",
                    "请使用本轮授权的完整资料 ID 或求解回执号。",
                )
    is_system = "inventory" in data
    needs_solver = (
        any(r["source"] == "openlca" for r in data["inventory"] + data["impacts"])
        if is_system
        else any(s["basis"] == "openlca" for s in data["scenarios"])
    )
    if not declared and (needs_solver or meta.get("systems")):
        error("/solver", "system", "本轮求解结果必须提供对应回执。")
    if declared and is_system and not needs_solver:
        error("/solver", "system", "采用求解回执时须指明引用它的清单或指标。")

    solver = None
    if declared and "systems" in meta:
        solver = meta["systems"].get(declared["system_receipt_id"])
        if (
            not solver
            or not solver.get("ok")
            or solver.get("operation") != "solve_system"
            or any(
                declared.get(k) != solver.get(k)
                for k in (
                    "system_receipt_id",
                    "product_system_id",
                    "amount",
                    "unit",
                    "impact_method_id",
                )
            )
        ):
            error(
                "/solver",
                "system",
                "求解回执与本轮产品系统、目标量、单位或方法不一致。",
            )
            return
    if is_system:
        _inventory(data, solver, error)
    else:
        _analysis(data, solver, error)


def validate_analysis(data: dict, meta: dict, error) -> None:
    """Run after structural validation. Skip archive lookups for static checks."""
    pending = [data]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, float) and not math.isfinite(item):
            error("", "finite", "数量须为有限数。")
            return
    try:
        _check_output(data, meta, error)
    except (KeyError, IndexError, TypeError, ValueError, OverflowError, AttributeError):
        error("", "analysis", "请核对结果中的数量范围、关系及回执结构。")
