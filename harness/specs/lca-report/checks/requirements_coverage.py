import re
from collections import Counter
from itertools import chain
from pathlib import Path

from spec_runtime.api import Finding


def check(ctx):
    doc = ctx.read_json("report_json")
    results = ctx.read_json("results")
    issues = []
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    is_diagnostic = (
        meta.get("delivery_mode") == "diagnostic"
        and isinstance(meta.get("diagnostic_blockers"), list)
        and bool(meta["diagnostic_blockers"])
    )
    if not doc["requirements_traceability"] or any(
        r["required"]
        and (
            not r["evidence"]
            or (r["status"] != "met" and not (is_diagnostic and r["status"] in ("partial", "not_met")))
        )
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
    issues.extend(_source_findings(ctx, doc))
    return issues


def _readable_location(ctx, value, locator):
    """Resolve citations under workspace/input (and artifacts); harness/knowledge is no longer valid (K4)."""
    rel = Path(value)
    if not value or ".." in rel.parts:
        return False
    knowledge = ctx.knowledge
    if rel.parts[:2] == ("harness", "knowledge"):
        return False
    if rel.parts[:1] == ("workspace",):
        path = ctx.workspace.joinpath(*rel.parts[1:])
    elif rel.parts[:1] == ("input",):
        path = ctx.workspace / rel
    elif rel.parts[:1] in (("artifacts",), ("knowledge",)):
        # legacy "knowledge/..." under workspace is rejected; artifacts still ok
        if rel.parts[:1] == ("knowledge",):
            return False
        path = ctx.workspace / rel
    else:
        path = ctx.artifacts_root / rel
    allowed = [p for p in (ctx.workspace, knowledge) if p is not None]
    if not any(path.is_relative_to(base) for base in allowed):
        return False
    try:
        if path.resolve() != path or not path.is_file():
            return False
        with path.open("rb") as source:
            line_ref = re.search(r"(?:^|#)L([0-9+-][0-9L+-]*)", locator)
            if not line_ref:
                return True
            span = re.fullmatch(r"(\d+)(?:-L?(\d+))?", line_ref[1])
            if not span:
                return False
            first, last = int(span[1]), int(span[2] or span[1])
            return 0 < first <= last and any(n == last for n, _ in enumerate(source, 1))
    except (OSError, RuntimeError, ValueError):
        return False


def _upstream_path(ctx, kind):
    reader = ctx.inputs.get(f"{kind}_json")
    return reader.root if reader is not None else None


def _unverified_dois(ctx, dois):
    """Match each cited DOI against readable local sources in a single pass."""
    missing = {doi for doi in dois if re.fullmatch(r"10\.\d{4,9}/\S+", doi)}
    malformed = dois - missing
    if not missing:
        return malformed

    knowledge = ctx.knowledge
    roots = ((knowledge,) if knowledge else ()) + (
             (ctx.workspace / "input/bom", ctx.workspace / "input/lci") if ctx.workspace else ())
    paths = (
        path for root in roots if root.is_dir() and root.resolve() == root
        for path in root.rglob("*")
        if not any(part.startswith(".") for part in path.relative_to(root).parts)
        and path.relative_to(root).as_posix().lower() not in {"reference-notes.json", "readme.md"}
    )
    paths = chain(paths, (p for p in (_upstream_path(ctx, kind) for kind in ("bom", "mapping")) if p is not None))
    for path in paths:
        if path.suffix.lower() not in {
            ".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
            ".xml", ".html", ".rst", ".bib", ".ris",
        }:
            continue
        try:
            if not path.is_file() or path.resolve() != path:
                continue
            with path.open(encoding="utf-8-sig") as source:
                for line in source:
                    text = line.casefold()
                    missing = {doi for doi in missing if doi.casefold() not in text}
                    if not missing:
                        return malformed
        except (OSError, UnicodeError):
            continue
    return malformed | missing


def _source_findings(ctx, doc):
    issues = []
    citations = []
    for row in doc["evidence"]:
        path, _, fragment = row["path"].partition("#")
        # Remote literature URLs have no local file to open.
        if not re.match(r"https?://", path, re.I):
            if not _readable_location(ctx, path, fragment or row["locator"]):
                issues.append(Finding("report_evidence_locator_invalid", "warn",
                                      f"{row['id']} 的本地证据定位无效：{row['path']} {row['locator']}"))
        doi = row.get("doi", "").strip()
        if doi:
            citations.append((row["id"], doi))
    missing = _unverified_dois(ctx, {doi for _, doi in citations})
    for key, doi in citations:
        if doi in missing:
            issues.append(Finding("report_unverified_citation", "warn",
                                  f"{key} unverified_external_memory_citation：请核对 DOI {doi} 的本地出处"))
    counts = None
    for row in doc["provenance"]:
        ref = row.get("based_on_plan_calc_id", "").strip()
        if ref:
            if counts is None:
                counts = Counter()
                for calc in ctx.read_json("calc_plan")["calculations"]:
                    counts.update({v for v in (calc.get("id"), calc["product_system"]) if v})
            if counts[ref] != 1:
                issues.append(Finding("report_plan_calc_id_not_found", "warn",
                                      f"{row['target']} 无法唯一定位本轮计算项 {ref}"))
        if row["class"] == "tool_backed" and row.get("data_nature") == "inferred":
            issues.append(Finding("report_provenance_nature_conflict", "warn",
                                  f"{row['target']} 同时标记了工具支持和推断"))
    return issues
