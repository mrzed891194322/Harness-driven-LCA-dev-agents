"""本地审阅线索：排放方向、处置候选和台账数量。"""
import json
import re
from collections import Counter
from functools import cache
from pathlib import Path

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


def _upstream_bom(ctx):
    folder = ctx.artifacts_root / "bom"
    pattern = r"bom/bom(?:\.rev\d+)?\.json"
    for rel in getattr(ctx.node, "requires", ()):
        if re.fullmatch(pattern, rel):
            return ctx.artifacts_root / rel
    versions = [(0, folder / "bom.json")]
    for path in folder.glob("bom.rev*.json"):
        match = re.fullmatch(r"bom\.rev(\d+)\.json", path.name)
        if match and path.is_file():
            versions.append((int(match[1]), path))
    return max(versions)[1]


def _unverified_dois(ctx, dois):
    """Match each cited DOI against readable local sources in a single pass."""
    missing = {doi for doi in dois if re.fullmatch(r"10\.\d{4,9}/\S+", doi)}
    malformed = dois - missing
    if not missing:
        return malformed

    knowledge = (ctx.repo_root or ctx.workspace.parent) / "harness/knowledge"
    roots = (knowledge / "inputs", knowledge / "uploads", ctx.workspace / "knowledge/inputs",
             ctx.artifacts_root / "bom/references", ctx.artifacts_root / "mapping/references")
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


def _entity_ids(path):
    """The foreground entity itself and background UUIDs linked by its exchanges."""
    try:
        if not path.is_file() or path.resolve() != path:
            return set()
        entity = json.loads(path.read_bytes())
    except (OSError, ValueError, RuntimeError):
        return set()
    if not isinstance(entity, dict):
        return set()
    ids = {entity["@id"]} if isinstance(entity.get("@id"), str) else set()
    exchanges = entity.get("exchanges")
    if not isinstance(exchanges, list):
        return ids
    for exchange in exchanges:
        if not isinstance(exchange, dict):
            continue
        for key in ("flow", "defaultProvider"):
            ref = exchange.get(key)
            if isinstance(ref, dict) and isinstance(ref.get("@id"), str):
                ids.add(ref["@id"])
    return ids


def check_mapping_lineage(ctx: CheckContext) -> list[Finding]:
    findings = []
    citations = []
    folder = _lci(ctx)
    entity_ids = cache(_entity_ids)  # Cache only for this submission.

    @cache
    def all_lci_ids():
        return {key for path in folder.rglob("*.json") for key in entity_ids(path)}

    @cache
    def bom_ids():
        path = _upstream_bom(ctx)
        try:
            if path.is_file() and path.resolve() == path:
                doc = json.loads(path.read_bytes())
                if isinstance(doc, dict) and isinstance(doc.get("items"), list):
                    return {r["item_id"] for r in doc["items"]
                            if isinstance(r, dict) and isinstance(r.get("item_id"), str)}
        except (OSError, ValueError, RuntimeError):
            pass
        return set()

    for row in ctx.read_json("mapping_json").get("items", []):
        trace = row.get("source_trace") or {}
        key = row.get("item_id")
        refs = trace.get("based_on_bom_items") or []
        missing = [ref for ref in refs if ref not in bom_ids()]
        if missing:
            findings.append(Finding("mapping_bom_ref_missing", "warn", f"{key} 的上游 BOM 引用不存在：{missing}"))
        dataset = trace.get("dataset") or {}
        uuid = (dataset.get("uuid") or "").strip()
        anchor = (trace.get("based_on_candidate") or uuid).strip()
        candidates = row.get("candidates") or []
        self_built = not candidates and re.search(r"自建|新建前景|不计入模型|计划允许排除|缺口", row.get("selection_reason", ""))
        if anchor and trace.get("data_nature") != "inferred" and not self_built:
            if not any(anchor in candidate for candidate in candidates):
                findings.append(Finding("mapping_selection_not_in_candidates", "warn",
                                        f"{key} 的候选记录中未找到 {anchor}"))
        rel = (dataset.get("lci_path") or "").strip()
        if rel:
            path = folder / rel
            if Path(rel).is_absolute() or ".." in Path(rel).parts or path.suffix != ".json":
                ids = set()
            else:
                ids = entity_ids(path)
            mismatch = not ids or bool(uuid and uuid not in ids)
        elif uuid:
            mismatch = uuid not in all_lci_ids()
        else:
            mismatch = False
        if mismatch:
            findings.append(Finding("mapping_lci_file_or_uuid_mismatch", "warn",
                                    f"{key} 在 {folder.name}/{rel} 无法核对实体或交换 UUID {uuid}"))
        doi = (trace.get("citation") or {}).get("doi", "").strip()
        if doi:
            citations.append((key, doi))
    missing_dois = _unverified_dois(ctx, {doi for _, doi in citations})
    for key, doi in citations:
        if doi in missing_dois:
            findings.append(Finding("mapping_unverified_citation", "warn", f"{key} 的 DOI 缺少可核查的本地出处：{doi}"))
    return findings
