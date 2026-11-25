import json
import re

from spec_runtime.api import Finding


def _upstream_ids(ctx, kind):
    folder = ctx.artifacts_root / kind
    if folder.resolve() != ctx.artifacts_root.resolve() / kind:
        return None
    versions = []
    for path in folder.glob(f"{kind}*.json"):
        match = re.fullmatch(rf"{kind}(?:\.rev(\d+))?\.json", path.name)
        if match and path.is_file() and path.resolve() == folder.resolve() / path.name:
            versions.append((int(match[1] or 0), path))
    if not versions:
        return None
    selected = max(versions)[1] if ctx.node.rev else folder / f"{kind}.json"
    if not any(selected == path for _, path in versions):
        return None
    rows = json.loads(selected.read_bytes()).get("items", [])
    return {r.get("item_id") for r in rows if isinstance(r, dict)}


def check(ctx):
    report = ctx.read_json("report_json")
    results = ctx.read_json("results")
    issues = []
    evidence = {r["id"] for r in report["evidence"]}
    if len(evidence) != len(report["evidence"]):
        issues.append(Finding("dangling_evidence_ref", "block", "证据 ID 重复"))
    reqs = report["requirements_traceability"]
    if len({r["req_id"] for r in reqs}) != len(reqs):
        issues.append(Finding("duplicate_requirement", "block", "需求 ID 重复"))
    for group in (
        "requirements_traceability",
        "results_commentary",
        "comparisons_discussion",
        "hotspots_and_contributions",
        "conclusions",
        "sensitivity",
        "provenance",
    ):
        for row in report[group]:
            for ref in row["evidence"]:
                if ref not in evidence:
                    issues.append(Finding("dangling_evidence_ref", "block", f"{group}: {ref}"))
    keys = {
        (r["case"], r["scenario"], r["product_system"], cat)
        for r in results["results"]
        for cat in r["impacts"]
    }
    for row in report["results_commentary"]:
        key = tuple(row[k] for k in ("case", "scenario", "product_system", "category"))
        if key not in keys:
            issues.append(Finding("dangling_result_ref", "block", str(key)))
    comparisons = {r["id"] for r in results["comparisons"]}
    for row in report["comparisons_discussion"]:
        if row["comparison_id"] not in comparisons:
            issues.append(Finding("dangling_comparison_ref", "block", row["comparison_id"]))
    for kind in ("bom", "mapping"):
        ids = _upstream_ids(ctx, kind)
        if ids is not None:
            for row in report["functional_unit_alignment"]:
                for key in set(row["item_ids"]) - ids:
                    issues.append(Finding("dangling_item_ref", "block", f"{kind}: {key}"))
    for row in report["sections"]:
        if re.search(r"^ {0,3}(?:#{1,2}\s|\|.*\||[^\n]*\|\s*:?-{3,})", row["text"], re.M):
            issues.append(Finding("section_structure_violation", "block", str(row["section"])))
    return issues
