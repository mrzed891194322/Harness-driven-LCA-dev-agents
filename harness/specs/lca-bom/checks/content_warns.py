"""只读核对结构化清单与同批 Markdown 台账。"""
import re

from spec_runtime.api import CheckContext, Finding


def check_bom_content_warns(ctx: CheckContext) -> list[Finding]:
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
    return findings
