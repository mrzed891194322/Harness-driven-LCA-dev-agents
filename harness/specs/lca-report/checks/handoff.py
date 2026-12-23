"""Verify the report's cross-references to the approved model and calculations."""
import math
from pathlib import Path

from spec_runtime.api import Finding


def _key(row):
    return row.get("case"), row.get("scenario"), row.get("product_system")


def check(ctx):
    doc = ctx.read_json("report_json")
    if ("validation_json" not in ctx.inputs and "analysis_json" not in ctx.inputs
            and not any("product_system" in r for r in doc["functional_unit_alignment"])):
        # Offline pre-v3 archives have no readback or interpretation files.
        return []
    missing = [s for s in ("validation_json", "analysis_json", "bom_json", "mapping_json") if not ctx.inputs.get(s)]
    if missing:
        return [Finding("report_input_missing", "block", f"缺少上游交付：{missing}")]
    results = ctx.read_json("results")
    bom = ctx.read_json("bom_json")
    models = {_key(r): r for r in ctx.read_json("validation_json")["systems"]}
    cases = {_key(r): r["evidence"] for r in ctx.read_json("analysis_json")["cases"]}
    source = {_key(r): r["raw"] for r in results["results"]}
    alignment = {_key(r): r for r in doc["functional_unit_alignment"]}
    findings = []
    if cases != source or models.keys() != source.keys() or alignment.keys() != source.keys() or (
        len(alignment) != len(doc["functional_unit_alignment"])
    ):
        return [Finding("report_case_coverage", "block", "功能单位对照、解释、结果和模型情景不一致")]
    method = results["method"]
    if doc["goal_scope"]["impact_method"] not in (method["name"], f"{method['name']} ({method['uuid']})"):
        findings.append(Finding("report_method", "block", "报告的 LCIA 方法与计算方法不一致"))
    fu = results["functional_unit"]
    if doc["goal_scope"]["functional_unit"] != fu or fu != bom["functional_unit"]:
        findings.append(Finding("report_functional_unit", "block", "功能单位与前景清单或结果不符"))
    scoped = {(r["case"], r["scenario"]): set(r["item_ids"]) for r in bom["scenarios"]}
    for result in results["results"]:
        key = _key(result)
        row, model = alignment[key], models[key]
        if not (
            row["functional_unit"] == fu and row.get("reference_flow_id") == model["reference_flow"]
            and row["unit"] == model["unit"] and row["basis"].strip() and row["reference_flow"].strip()
            and math.isclose(row["amount"], model["amount"], rel_tol=1e-9)
            and math.isclose(row["amount"], result["amount"], rel_tol=1e-9)
        ):
            findings.append(Finding("report_alignment", "block", f"{key} 功能单位、参考流、单位或数量不符"))
        if not row["item_ids"] or not set(row["item_ids"]) <= scoped.get(key[:2], set()):
            findings.append(Finding("report_scenario_items", "block", f"{key} 未引用本情景清单条目"))
    if {_key(r) for r in doc["results_commentary"] if r["evidence"] and r["commentary"].strip()} != source.keys():
        findings.append(Finding("report_commentary", "block", "每个计算情景须有解释和证据"))
    if {r["comparison_id"] for r in doc["comparisons_discussion"] if r["evidence"]} != {
        r["id"] for r in results["comparisons"]
    }:
        findings.append(Finding("report_comparisons", "block", "须覆盖全部已计算的比较"))
    if not doc["requirements_traceability"] or any(
        r["required"] and (r["status"] != "met" or not r["evidence"]) for r in doc["requirements_traceability"]
    ):
        findings.append(Finding("report_requirement_missing", "block", "必做要求未完成或缺少证据，应回溯补齐"))
    if not all(v.strip() for v in (doc["meta"]["run_id"], doc["meta"]["product"], *doc["goal_scope"].values())):
        findings.append(Finding("report_scope", "block", "报告识别信息或目标与范围为空"))
    if not doc["provenance"] or not doc["conclusions"] or not doc["limitations_and_uncertainty"].strip():
        findings.append(Finding("report_incomplete", "block", "缺少出处、结论或局限说明"))
    evidence_files = {}
    for evidence in doc["evidence"]:
        kind = evidence["kind"]
        if kind not in ("raw", "results"):
            continue
        path = Path(evidence["path"])
        if path.parts[:1] == ("artifacts",):
            path = ctx.workspace / path
        else:
            path = ctx.artifacts_root / path
        if (path.resolve() != path or not path.is_file()
                or (kind == "results" and path != ctx.inputs["results"].root)
                or (kind == "raw" and not path.is_relative_to(ctx.inputs["raw_dir"].root))):
            findings.append(Finding("report_stale_evidence", "block", f"{evidence['id']} 未指向本轮计算文件"))
        else:
            evidence_files[evidence["id"]] = path
    for row in doc["results_commentary"]:
        ref = source.get(_key(row))
        if not ref:
            continue
        raw_path = Path(ref)
        expected = (ctx.artifacts_root if raw_path.parts[:1] == ("report",) else ctx.inputs["raw_dir"].root.parent) / raw_path
        if not any(evidence_files.get(e) in (expected, ctx.inputs["results"].root) for e in row["evidence"]):
            findings.append(Finding("report_case_evidence", "block", f"{_key(row)} 缺少对应情景的计算证据"))
    return findings
