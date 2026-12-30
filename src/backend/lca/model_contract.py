"""One model document. Reuse the existing provider and metering evidence contract."""

from __future__ import annotations

import math
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from harness.tools.shared.control_openlca import system_receipts
from harness.tools.shared.control_openlca.foreground_builder import same_unit

from .output_evidence import directory
from .storage import _digest, load_json, safe_id

RESULT_FIELDS = ("product_system", "solver", "inventory", "impacts")


def draft_schema(schema):
    """Before the one create action only the result fields may be absent."""
    return {
        **schema,
        "allOf": [
            rule for rule in schema["allOf"] if rule.get("$ref") != "#/$defs/delivery"
        ],
    }


def mapping_view(data):
    # Same row objects, not an independently editable second artifact.
    return {
        **{k: v for k, v in data.items() if k not in RESULT_FIELDS},
        "type": "mapping@4",
    }


def check_structure(doc, meta, error):
    if "plan_fields" in meta:
        plan = meta["plan_fields"]
        context = doc["context"]
        for key in sorted((plan.keys() | context.keys()) - {"database_status"}):
            if context.get(key, "") != plan.get(key, ""):
                error("/context/" + key, "plan", "与本次确认的计划不一致。")
    ids = set(meta.get("source_ids", []))
    if meta.get("has_notes"):
        ids.add("notes")
    for section in ("processes", "links"):
        for index, entry in enumerate(doc[section]):
            sid, _, locator = entry["ref"].partition("#")
            if not (sid in ids and locator.strip()):
                error(
                    f"/{section}/{index}/ref", "reference", "引用本轮完整资料 ID#位置。"
                )
    if doc["coverage"] == "no_data" and (doc["processes"] or doc["links"]):
        error("/coverage", "coverage", "已有工序或连接，不能按无数据交付。")
    if doc["coverage"] == "complete" and "product_system" in doc:
        try:
            check_network(doc)
        except ValueError as exc:
            error("/processes", "network", str(exc))


def check_network(doc):
    """Batch totals, one output per process. No implicit scaling of intermediate products."""
    basis = doc.get("reference_flow")
    root = doc.get("reference_process_id")
    processes = {p["id"]: p for p in doc["processes"]}
    if not basis or root not in processes or len(processes) != len(doc["processes"]):
        raise ValueError("请核对交付基准、唯一工序 ID 和最终参考工序。")
    product = processes[root]
    if (
        basis["name"] != product["product"]
        or not same_unit(basis["unit"], product["unit"])
        or basis["quantity"] != product["reference_quantity"]
    ):
        raise ValueError("最终工序的产品、数量或单位与交付基准不符。")
    ids = set()
    for row in doc["data"]["items"]:
        ids.add(row["id"])
        if row["state"] != "excluded" and (
            row.get("process") not in processes
            or row.get("adoption", {}).get("status") != "ready"
        ):
            raise ValueError(f"{row['id']} 缺少有效工序或计量依据。")
    parents = {pid: set() for pid in processes}
    amounts = defaultdict(list)
    for link in doc["links"]:
        key, pid = link["id"], link["process"]
        if key in ids or pid not in processes or not math.isfinite(link["quantity"]):
            raise ValueError(f"{key} 交换编号重复、所属工序或用量无效。")
        ids.add(key)
        if link["kind"] == "internal":
            provider = link["provider"]
            if (
                provider not in processes
                or provider == root
                or not same_unit(link["unit"], processes[provider]["unit"])
            ):
                raise ValueError(f"{key} 内部供方或参考单位不符。")
            parents[pid].add(provider)
            amounts[provider].append(link["quantity"])
    try:
        TopologicalSorter(parents).prepare()
    except CycleError:
        raise ValueError("内部循环未解决，不能按无循环系统入库。") from None
    for pid, p in processes.items():
        if not math.isfinite(p["reference_quantity"]):
            raise ValueError("工序产出量须为有限数。")
        if pid != root and not math.isclose(
            math.fsum(amounts[pid]), p["reference_quantity"], rel_tol=1e-12
        ):
            raise ValueError(f"{pid} 未接入最终工序或分配给下游的总量与整批产出不符。")


def build_plan(doc, export):
    check_network(doc)
    rows = {row["id"]: row for row in doc["data"]["items"]}
    exchanges = list(doc["links"])
    for item in export["accounting"]:
        row = rows[item["id"]]
        waste = row.get("exchange") == "waste"
        exchanges.append(
            dict(
                id=item["id"],
                process=row["process"],
                kind="waste" if waste else "external",
                direction="output" if waste else "input",
                quantity=item["quantity"],
                unit=item["unit"],
                provider=item["process_id"],
                flow_id=item["flow_id"],
                process_type=doc["context"].get("process_type"),
            )
        )
    if not export["accounting"]:
        raise ValueError("没有通过供方和计量检查的可计入项。")
    return dict(
        name=doc["reference_flow"]["name"],
        reference_process_id=doc["reference_process_id"],
        processes=doc["processes"],
        exchanges=exchanges,
    )


def build_path(control):
    return control.project._file(f"records/{safe_id(control.spec['owner'])}/build.json")


def source_digest(doc):
    return _digest({k: v for k, v in doc.items() if k not in RESULT_FIELDS})


def results(doc, system, record):
    """Bind the baseline to this exact newly created system, amount and method."""
    method = doc["context"].get("impact_method_id") or None
    basis = doc["reference_flow"]
    if (
        record.get("operation") != "solve_system"
        or record.get("resource_released") is not True
        or record.get("parameter") is not None
        or record.get("graph", {}).get("status") != "success"
        or record.get("product_system_id") != system["product_system_id"]
        or record.get("reference_process_id") != system["reference_process_id"]
        or record.get("amount") != basis["quantity"]
        or not same_unit(record.get("unit"), basis["unit"])
        or record.get("impact_method_id") != method
        or not record.get("inventory")
        or bool(record.get("impacts")) != bool(method)
    ):
        raise ValueError("基准求解回执与新建系统、目标量、方法或结果不符。")
    return dict(
        product_system=system,
        solver={
            k: record[k]
            for k in (
                "product_system_id",
                "system_receipt_id",
                "amount",
                "unit",
                "impact_method_id",
            )
        },
        inventory=record["inventory"],
        impacts=record["impacts"],
    )


def verify(control, doc, export):
    """Only host records may establish a write or a calculation. No IPC on delivery."""
    path = build_path(control)
    if doc["coverage"] != "complete":
        if path.exists():
            return [
                dict(
                    path="/coverage",
                    code="build",
                    message="已有写库记录，请核查本次写入，不可降为缺证交付。",
                )
            ]
        return []
    try:
        if not path.is_file():
            raise ValueError("尚未建模，请核对准备数据并调用 build_model。")
        build = load_json(path)
        if (
            build["status"] != "verified"
            or build["owner"] != control.spec["owner"]
            or build["source_digest"] != source_digest(doc)
            or build["plan_digest"] != _digest(build_plan(doc, export))
        ):
            raise ValueError("建模依据已变化，原回执失效。请核对工序、来源和计入项。")
        key = build["system_receipt_id"]
        record = system_receipts.read_record(
            directory(control.project, control.spec["run_id"]), key
        )
        if build["system_digest"] != _digest(record):
            raise ValueError("已归档的求解回执发生变化。")
        expected = results(doc, build["product_system"], record)
        for k, value in expected.items():
            if doc.get(k) != value:
                raise ValueError(f"{k} 与本次实际回读或求解回执不符。")
        export.update(build=build, systems={key: record})
    except (ValueError, KeyError, OSError, TypeError) as exc:
        return [dict(path="/product_system", code="build", message=str(exc)[:400])]
    return []
