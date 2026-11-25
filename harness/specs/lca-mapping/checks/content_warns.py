"""本地审阅线索：排放方向、处置候选和台账数量。"""
import json
import re
from collections import Counter

from spec_runtime.api import CheckContext, Finding


def _lci(ctx):
    if ctx.escape:
        raise RuntimeError("escape_check_reads_files")
    return ctx.artifacts_root / "mapping" / (f"LCI.rev{ctx.node.rev}" if ctx.node.rev else "LCI")


def _entities(ctx, kind):
    folder = _lci(ctx) / kind
    if folder.resolve() != folder:
        return
    for path in sorted(folder.rglob("*.json")):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            entity = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # check_lci_dir reports unreadable JSON as a blocker.
        if isinstance(entity, dict):
            yield entity


def _inputs(process):
    exchanges = process.get("exchanges")
    if isinstance(exchanges, list):
        yield from (x for x in exchanges if isinstance(x, dict) and x.get("isInput") is True)


def check_emission_direction(ctx: CheckContext) -> list[Finding]:
    flows = {x["@id"]: x for x in _entities(ctx, "flows") if isinstance(x.get("@id"), str)}
    findings = []
    for process in _entities(ctx, "processes"):
        for exchange in _inputs(process):
            ref = exchange.get("flow")
            if exchange.get("isQuantitativeReference") is True or not isinstance(ref, dict):
                continue
            entity = flows.get(ref.get("@id"), {}) if isinstance(ref.get("@id"), str) else {}
            labels = " ".join(str(flow.get(k, "")) for flow in (entity, ref) for k in ("category", "categoryPath", "name"))
            if any(f.get("flowType") == "ELEMENTARY_FLOW" for f in (ref, entity)) or re.search(
                r"Emission to |环境排放", labels, re.I
            ):
                findings.append(Finding("emission_direction_suspect", "warn", f"{process.get('@id')} 将排放流列为输入：{labels.strip()}"))
    return findings


def check_unassessed_disposal(ctx: CheckContext) -> list[Finding]:
    findings = []
    for item in ctx.read_json("mapping_json").get("items", []):
        if not isinstance(item, dict) or item.get("candidates") != []:
            continue
        reason = item.get("selection_reason") or ""
        if "不计入模型" in reason or "计划允许排除" in reason:
            continue
        labels = " ".join(str(item.get(k) or "") for k in ("selection_reason", "flow_name", "process_name", "provider_name"))
        if re.search(r"库内无.*专用.*活动|0\s*命中|无候选", reason) or re.search(
            r"waste|disposal|treatment|焚烧|处置", labels, re.I
        ):
            findings.append(Finding("disposal_candidates_unassessed", "warn", f"{item.get('item_id')} 缺少候选记录"))
    return findings


def check_ledger_counts(ctx: CheckContext) -> list[Finding]:
    findings = []
    ledger = _lci(ctx) / "human_readable_mapping.md"
    text = ledger.read_text(encoding="utf-8") if ledger.is_file() and ledger.resolve() == ledger else ""
    if not text.strip():
        findings.append(Finding("mapping_md_missing", "warn", "缺少非空 human_readable_mapping.md"))
    requires = getattr(ctx.node, "requires", ())
    rel = next((r for r in requires if re.fullmatch(r"bom/bom(?:\.rev\d+)?\.json", r)), "bom/bom.json")
    bom = ctx.artifacts_root / rel
    if bom.is_file() and bom.resolve() == bom:
        try:
            upstream = json.loads(bom.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            upstream = None
        items = upstream.get("items") if isinstance(upstream, dict) else None
        if isinstance(items, list) and all(isinstance(row, dict) for row in items):
            expected = Counter(row.get("item_id") for row in items if isinstance(row.get("item_id"), str))
            actual = Counter(row.get("item_id") for row in ctx.read_json("mapping_json").get("items", []) if isinstance(row, dict))
            if actual != expected or any(n != 1 for n in expected.values()) or sum(actual.values()) != len(items):
                findings.append(Finding("mapping_bom_count_mismatch", "warn", "映射条目与上游 BOM 未一一对应"))
    processes = list(_entities(ctx, "processes"))
    foreground = {p["@id"] for p in processes if isinstance(p.get("@id"), str)}
    pairs = set()
    for process in processes:
        inputs = list(_inputs(process))
        counts = re.findall(r"(\d+)\s*(?:项外部投入|条输入交换)", str(process.get("description", "")))
        if any(int(n) != len(inputs) for n in counts):
            findings.append(Finding("process_exchange_count_mismatch", "warn", f"{process.get('@id')} 实有 {len(inputs)} 条输入交换"))
        for exchange in inputs:
            provider, flow = exchange.get("defaultProvider"), exchange.get("flow")
            if isinstance(provider, dict) and isinstance(flow, dict):
                pid, fid = provider.get("@id"), flow.get("@id")
                if isinstance(pid, str) and pid and pid not in foreground and isinstance(fid, str) and fid:
                    pairs.add((pid, fid))
    counts = re.findall(r"(\d+)\s*对|counts\.pairs\s*=\s*(\d+)", text)
    if any(int(n or m) != len(pairs) for n, m in counts):
        findings.append(Finding("provider_pair_count_mismatch", "warn", f"台账与实测 {len(pairs)} 对背景 Provider/Flow 不符"))
    return findings
