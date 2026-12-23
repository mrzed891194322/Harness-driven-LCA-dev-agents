"""Trace calculated values back to this revision's raw tool responses."""

import json
import math
from pathlib import PurePosixPath

from spec_runtime.api import Finding


def _close(a, b):
    return all(type(x) in (float, int) and math.isfinite(x) for x in (a, b)) and math.isclose(
        a, b, rel_tol=1e-9
    )


def _raw_key(ref, rev):
    parts = PurePosixPath(ref).parts
    if parts[:1] == ("report",):
        parts = parts[1:]
    dirs = {f"raw.rev{rev}" if rev else "raw"}
    if len(parts) < 2 or parts[0] not in dirs or ".." in parts or not parts[-1].endswith(".json"):
        return None
    return "/".join(parts[1:])


def check(ctx):
    raw = ctx.outputs["raw_dir"]
    problems = []
    documents = {}
    for key in raw.list_files():
        if not key.endswith(".json"):
            problems.append(Finding("raw_invalid", "block", f"非计算文件：{key}"))
            continue
        target = raw.root / key
        if target.resolve() != ctx.artifacts_root.resolve() / target.relative_to(ctx.artifacts_root):
            return [Finding("raw_invalid", "block", key)]
        try:
            doc = json.loads(raw.read_text(key))
        except ValueError:
            doc = None
        if (
            not isinstance(doc, dict)
            or doc.get("schema") != "openlca/raw-lcia-results"
            or doc.get("status") != "success"
            or doc.get("error")
            or not isinstance(doc.get("impact_categories"), list)
            or not doc["impact_categories"]
        ):
            problems.append(Finding("raw_invalid", "block", key))
            continue
        if doc.get("resource_released") is not True:
            problems.append(Finding("raw_not_released", "block", key))
        documents[key] = doc
    if problems:
        return problems
    if not documents:
        return [Finding("raw_missing", "block", "本轮 raw 目录缺少计算结果 JSON")]
    results = ctx.read_json("results")
    plans = ctx.read_json("calc_plan")["calculations"]
    plan = {(p["product_system"], p["impact_method"]): p for p in plans}
    calc_ids = [p["id"] for p in plans if "id" in p]
    if len(set(calc_ids)) != len(calc_ids):
        problems.append(Finding("duplicate_calculation_id", "block", "计算项 id 重复"))
    visited, raw_refs, impacts = set(), set(), {}
    for row in results["results"]:
        key = _raw_key(row["raw"], ctx.rev)
        if key not in documents:
            problems.append(Finding("raw_ref_missing", "block", row["raw"]))
            continue
        doc = documents[key]
        if key in raw_refs:
            problems.append(Finding("raw_reused", "block", f"重复引用计算记录：{key}"))
        raw_refs.add(key)
        identity = (row["product_system"], results["method"]["uuid"])
        visited.add(identity)
        setup = doc.get("calculation_setup")
        if (
            not isinstance(setup, dict)
            or not _close(setup.get("amount"), row["amount"])
            or not _close(plan.get(identity, {}).get("amount"), row["amount"])
        ):
            problems.append(Finding("amount_mismatch", "block", key))
        calc = plan.get(identity, {})
        for field in ("case", "scenario"):
            if field in calc and calc[field] != row[field]:
                problems.append(Finding("calculation_case_mismatch", "block", f"{key}: {field}"))
        if isinstance(setup, dict):
            for field, default in (("allocation", None), ("regionalized", False), ("costs", False), ("parameters", {})):
                if calc.get(field, default) != setup.get(field, default):
                    problems.append(Finding("calculation_setup_mismatch", "block", f"{key}: {field}"))
        for field, expected in zip(("product_system", "impact_method"), identity):
            if not isinstance(doc.get(field), dict) or doc[field].get("id") != expected:
                problems.append(Finding("raw_invalid", "block", f"{key}: {field} UUID"))
        method = doc.get("impact_method")
        if isinstance(method, dict) and method.get("name") and method["name"] != results["method"]["name"]:
            problems.append(Finding("method_name_mismatch", "block", f"{key} 方法名称与 raw 不一致"))
        cats = {
            c["name"]: c
            for c in doc["impact_categories"]
            if isinstance(c, dict) and isinstance(c.get("name"), str)
        }
        values = row["impacts"]
        if (
            len(cats) != len(doc["impact_categories"])
            or cats.keys() != values.keys()
            or any(
                not _close(cats[k].get("amount"), val["value"]) or cats[k].get("unit") != val["unit"]
                for k, val in values.items()
                if k in cats
            )
        ):
            problems.append(Finding("impact_value_mismatch", "block", key))
        for category, val in values.items():
            identity_key = (row["case"], row["scenario"], category)
            if identity_key in impacts:
                problems.append(Finding("raw_invalid", "block", f"重复情景指标：{identity_key}"))
            impacts[identity_key] = val
    if set(plan) != visited or len(plan) != len(plans) or set(documents) != raw_refs:
        problems.append(Finding("raw_invalid", "block", "计算计划、raw 与结果未一一覆盖"))
    comparison_ids = set()
    for row in results["comparisons"]:
        if row["id"] in comparison_ids:
            problems.append(Finding("comparison_duplicate", "block", row["id"]))
        comparison_ids.add(row["id"])
        points = [
            impacts.get((row[k]["case"], row[k]["scenario"], row["category"])) for k in ("base", "other")
        ]
        base, other = points
        if base and other and base is not other and base["unit"] == other["unit"]:
            delta = other["value"] - base["value"]
            pct = row["rel_pct"]
            if _close(delta, row["delta"]) and (
                (base["value"] == 0 and pct is None)
                or (base["value"] != 0 and _close(100 * delta / base["value"], pct))
            ):
                continue
        problems.append(Finding("comparison_math_mismatch", "block", row["id"]))
    return problems
