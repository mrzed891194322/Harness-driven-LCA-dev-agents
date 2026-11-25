import re

from spec_runtime.api import Finding


def check(ctx):
    doc = ctx.read_json("report_json")
    results = ctx.read_json("results")
    issues = []
    if not doc["requirements_traceability"] or any(
        r["required"] and (r["status"] != "met" or not r["evidence"])
        for r in doc["requirements_traceability"]
    ):
        issues.append(Finding("requirements_coverage", "warn", "必做需求的落实或证据待核对"))
    if (
        not doc["functional_unit_alignment"]
        or not doc["sensitivity"]
        or (len(results["results"]) > 1 and not doc["comparisons_discussion"])
    ):
        issues.append(
            Finding("fu_comparison_sensitivity_present", "warn", "缺少功能单位对照、比较或敏感性讨论")
        )
    for row in doc["results_commentary"] + doc["comparisons_discussion"]:
        if re.search(r"\d+\.\d+", row["commentary"]):
            issues.append(Finding("narrative_numbers", "warn", "解释文字中的小数应引用结构化结果"))
    return issues
