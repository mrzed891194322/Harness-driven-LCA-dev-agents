"""Validate handoffs from model readback to calculations and interpretation."""
import math

from spec_runtime.api import Finding


def _key(row):
    return row["case"], row["scenario"], row["product_system"]


def check(ctx):
    models = ctx.read_json("validation_json")["systems"]
    results = ctx.read_json("results")["results"]
    cases = ctx.read_json("analysis_json")["cases"]
    by_id = {_key(row): row for row in models}
    evidence = {_key(row): row["evidence"] for row in cases}
    expected = {_key(row): row["raw"] for row in results}
    findings = []
    if ctx.read_json("results")["functional_unit"] != ctx.read_json("bom_json")["functional_unit"]:
        findings.append(Finding("functional_unit_mismatch", "block", "计算结果须沿用清单功能单位"))
    if len(by_id) != len(models) or len(expected) != len(results) or by_id.keys() != expected.keys():
        findings.append(Finding("model_coverage", "block", "计算情景与已验证的产品系统不一致"))
    if len(evidence) != len(cases) or evidence != expected:
        findings.append(Finding("analysis_coverage", "block", "每个计算情景须有解释并引用对应 raw"))
    for row in results:
        model = by_id.get(_key(row))
        if model and not math.isclose(model["amount"], row["amount"], rel_tol=1e-9):
            findings.append(Finding("model_amount", "block", f"{_key(row)} 计算量与核实的参考流不符"))
    return findings
