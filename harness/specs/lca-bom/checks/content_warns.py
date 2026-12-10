"""只读核对结构化清单与同批 Markdown 台账。"""
import re
from pathlib import Path

from spec_runtime.api import Finding, ProductCheckContext


def check_bom_content_warns(ctx: ProductCheckContext) -> list[Finding]:
    items = ctx.read_json("bom_json").get("items", [])
    ledger = ctx.outputs["bom_md"].read_text()
    ids = set()
    findings = []
    for row in items:
        if not isinstance(row, dict):
            continue
        key = row.get("item_id")
        if key and key in ids:
            findings.append(Finding("bom_duplicate_item_id", "warn", f"BOM 条目重复：{key}"))
        if key:
            ids.add(key)
        status = row.get("extraction_status")
        if status == "extracted" and (row.get("quantity") is None or not (row.get("unit") or "").strip()):
            findings.append(Finding("bom_extracted_incomplete", "warn", f"{key} 已提取但缺少数量或单位"))
        disposal = re.search(r"排放|处置|焚烧|emission|disposal|treatment", str(row.get("name")), re.I)
        if not (row.get("gap") or "").strip() and (
            status in ("partial", "unreadable") or row.get("quantity") is None or (disposal and not row.get("process"))
        ):
            findings.append(Finding("bom_gap_or_disposal_unnoted", "warn", f"{key} 未记录缺口或处置工序"))
    counts = re.findall(r"共\s*(\d+)\s*条|(\d+)\s*条\s*BOM", ledger, re.I)
    missing = sorted(key for key in ids if not re.search(r"(?<![\w-])" + re.escape(key) + r"(?![\w-])", ledger))
    if missing or any(int(first or second) != len(items) for first, second in counts):
        findings.append(Finding("bom_ledger_count_mismatch", "warn", f"BOM 台账与 {len(items)} 项不符，漏列 {missing}"))
    findings.extend(_source_findings(ctx, items, ids))
    return findings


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


def _source_findings(ctx, items, ids):
    findings = []
    citations = []
    for row in items:
        if not isinstance(row, dict):
            continue
        key = row.get("item_id")
        if row.get("extraction_status") == "extracted":
            locations = row.get("source_locations") or []
            invalid = []
            for location in locations:
                value, sep, locator = location.strip().partition("#")
                # Older source_locations may be plain document labels without a file path.
                if not row.get("source_trace") and value and not sep and "/" not in value and not Path(value).suffix:
                    continue
                if not _readable_location(ctx, value, locator):
                    invalid.append(location)
            if not locations or invalid:
                findings.append(Finding("bom_source_location_unresolvable", "warn",
                                        f"{key} 缺少可读的原始定位：{invalid}"))
        trace = row.get("source_trace") or {}
        refs = trace.get("based_on_items") or []
        bad_refs = [ref for ref in refs if ref == key or ref not in ids]
        basis = trace.get("raw_basis") or {}
        has_basis = any(v is not None and str(v).strip() for v in basis.values())
        if bad_refs or (trace.get("data_nature") == "converted" and not
                        (has_basis or refs or (trace.get("derivation_note") or "").strip())):
            findings.append(Finding("bom_conversion_lineage_incomplete", "warn",
                                    f"{key} 请核查换算依据及同表引用：{bad_refs}"))
        doi = (trace.get("citation") or {}).get("doi", "").strip()
        if doi:
            citations.append((key, doi))
    missing = _unverified_dois(ctx, {doi for _, doi in citations})
    for key, doi in citations:
        if doi in missing:
            findings.append(Finding("bom_unverified_citation", "warn", f"{key} 的 DOI 缺少可核查的本地出处：{doi}"))
    return findings
