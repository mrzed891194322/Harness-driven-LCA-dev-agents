"""Cross-check submitted JSON-LD against the readback ledger, without IPC."""
import json
import math

from spec_runtime.api import Finding, ProductCheckContext


def _id(obj):
    value = obj.get("@id") if isinstance(obj, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def check_lci_dir(ctx: ProductCheckContext) -> list[Finding]:
    lci = ctx.outputs["lci_dir"]
    if not lci.root.is_dir() or lci.root.resolve() != lci.root:
        return [Finding("lci_dir_missing", "block", f"缺少 LCI 目录：{lci.root.name}")]
    findings = []
    files = set(lci.list_files())
    ledger = "human_readable_mapping.md"
    if ledger not in files or not lci.read_text(ledger).strip():
        findings.append(Finding("lci_ledger_missing", "block", f"缺少 {ledger}"))
    entities = {"product_systems": {}, "processes": {}, "flows": {}}
    for rel in sorted(files):
        if not rel.endswith(".json"):
            continue
        kind = rel.split("/")[0]
        try:
            doc = json.loads(lci.read_text(rel))
        except (OSError, ValueError) as exc:
            findings.append(Finding("lci_json_invalid", "block", f"{rel}: {exc}"))
            continue
        uid = _id(doc)
        if kind not in entities or not uid or uid in entities[kind]:
            findings.append(Finding("lci_entity_invalid", "block", f"{rel} 路径不合规、缺少或重复 @id"))
            continue
        entities[kind][uid] = doc

    references = {}
    links = set()
    flows = set()
    for pid, process in entities["processes"].items():
        exchanges = process.get("exchanges")
        if not isinstance(exchanges, list) or any(
            not isinstance(x, dict) or not isinstance(x.get("isInput"), bool) or not _id(x.get("flow"))
            for x in exchanges
        ):
            findings.append(Finding("lci_exchange_invalid", "block", f"{pid} 缺少交换、方向或流 ID"))
            continue
        for x in exchanges:
            fid = _id(x["flow"])
            flows.add(fid)
            links.add((fid, _id(x.get("defaultProvider"))))
        refs = [x for x in exchanges if x.get("isQuantitativeReference") is True]
        if len(refs) != 1:
            findings.append(Finding("lci_reference_count", "block", f"{pid} 应恰有一个定量参考交换"))
            continue
        ref = refs[0]
        fid = _id(ref["flow"])
        waste = entities["flows"].get(fid, {}).get("flowType") == "WASTE_FLOW"
        if ref["isInput"] != waste:
            findings.append(Finding("lci_reference_direction", "block", f"{pid} 定量参考交换方向错误"))
        references[pid] = ref

    for row in ctx.read_json("mapping_json")["items"]:
        if row["disposition"] == "excluded":
            continue
        fid, provider = row["flow_id"], row["provider_id"]
        if not fid or fid not in flows or (provider and (fid, provider) not in links):
            findings.append(Finding("mapping_exchange_missing", "block",
                                    f"{row['item_id']} 找不到承接流 {fid} 与供应商 {provider} 的交换"))
    systems = ctx.read_json("validation_json")["systems"]
    ids = [row["product_system"] for row in systems]
    if len(set(ids)) != len(ids) or set(ids) != set(entities["product_systems"]):
        findings.append(Finding("validation_systems", "block", "Product System 与读回台账必须一一对应"))
    cases = {(r["case"], r["scenario"]) for r in systems}
    expected = {(r["case"], r["scenario"]) for r in ctx.read_json("bom_json").get("scenarios", [])}
    if len(cases) != len(systems) or (expected and cases != expected):
        findings.append(Finding("validation_scenarios", "block", "产品系统与前景情景必须一一对应"))
    for row in systems:
        sid, pid = row["product_system"], row["reference_process"]
        system = entities["product_systems"].get(sid, {})
        if pid not in references or _id(system.get("refProcess")) != pid:
            findings.append(Finding("validation_process", "block", f"{sid} 参考过程不符或缺失"))
            continue
        graph = row["graph"]
        expected = system.get("expectedProcessIds")
        if (not isinstance(expected, list) or not all(isinstance(x, str) for x in expected)
                or pid not in expected or not set(expected) <= references.keys()
                or set(expected) != set(graph["expected_process_ids"])
                or graph["total_nodes"] < len(set(expected)) or graph["product_system"]["id"] != sid
                or any(graph.get(k) for k in ("broken_links", "disconnected_nodes", "missing_expected_nodes", "error"))):
            findings.append(Finding("validation_graph", "block", f"{sid} 读回图的系统、预期前景过程或连接异常"))
        if (system.get("linkingMode") != "auto" or system.get("preferDefaultProviders") is not True
                or "processLinks" in system or "processes" in system):
            findings.append(Finding("validation_linking", "block", f"{sid} 须自动链接并优先使用默认供应商"))
        ref = references[pid]
        if _id(ref["flow"]) != row["reference_flow"]:
            findings.append(Finding("validation_flow", "block", f"{sid} 参考流与定量参考交换不符"))
        unit = ref.get("unit")
        if isinstance(unit, dict) and unit.get("name") and unit["name"] != row["unit"]:
            findings.append(Finding("validation_unit", "block", f"{sid} 参考单位与定量参考交换不符"))
        if not math.isfinite(row["amount"]):
            findings.append(Finding("validation_amount", "block", f"{sid} 参考流数量不是有限值"))
    return findings
