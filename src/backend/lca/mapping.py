"""Cross-check versioned mappings against its own evidence and any bound inventory.

The host supplies inventory metadata. A model's tool reference documents a
query, but this check does not access or authenticate a database.
"""

import math
import re
from graphlib import CycleError, TopologicalSorter

_RECEIPT_PLACEMENT = "主量回执仅用于 derived 的 quantity，供方折算回执写在 conversion。"


def _misplaced_receipts(doc):
    """Drafts can be incomplete. Only flag explicit contradictions."""
    data = doc.get("data")
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("trace"), list):
            continue
        for j, trace in enumerate(row["trace"]):
            if not isinstance(trace, dict) or not trace.get("calculation_id"):
                continue
            fields = trace.get("fields")
            if trace.get("origin") not in (None, "derived") or (
                isinstance(fields, list) and fields and "quantity" not in fields
            ):
                yield i, j, row.get("id"), trace


def check_receipt_placement(data, updated):
    """Do not block unrelated edits while an existing draft is being repaired."""
    if data.get("type") not in ("mapping@4", "model@1"):
        return
    prior = [(key, trace) for _, _, key, trace in _misplaced_receipts(data)]
    for i, j, key, trace in _misplaced_receipts(updated):
        if (key, trace) not in prior:
            raise ValueError(
                f"/data/items/{i}/trace/{j}/calculation_id (id={key}) {_RECEIPT_PLACEMENT}"
            )
        prior.remove((key, trace))


def calculated_basis(data):
    """Only new mappings can bind the output basis to a calculation receipt."""
    basis = data.get("reference_flow")
    if (
        data["type"] == "mapping@4"
        and basis
        and re.fullmatch(r"calc_[0-9a-f]{24}", basis["ref"])
    ):
        return basis
    return None


def validate_mapping(data, meta, error):
    """Run after JSON Schema, row ID and source binding validation."""
    inventory = meta.get("inventory_rows", {})
    bound = set(meta.get("inventory_ids", inventory))
    scope = set(meta.get("mapping_ids", bound))
    reuse = any(k in meta for k in ("inventory_ids", "inventory_rows", "mapping_ids"))
    handled = set()
    counted = set()
    coverage = data["coverage"]
    unavailable = data["context"].get("database_status") in ("unavailable", "mismatch")
    for i, row in enumerate(data["data"]["items"]):
        path = f"/data/items/{i}"
        state = row["state"]
        if inventory_id := row.get("inventory_id"):
            if inventory_id not in bound:
                error(
                    path + "/inventory_id", "reference", "未绑定此清单行，请核对来源。"
                )
            elif inventory_id in handled:
                error(path + "/inventory_id", "duplicate", "同一清单行只能处置一次。")
            else:
                handled.add(inventory_id)
                _check_inventory(
                    row, inventory.get(inventory_id, {}), scope, path, error
                )
        elif reuse:
            error(
                path + "/inventory_id",
                "reference",
                "已绑定标准清单，须引用清单行。附加资料仅作佐证。",
            )
        _check_evidence(row, counted, path, error, current=data["type"] == "mapping@4")
        _check_candidates(
            row, path, error, allow_held=data["type"] in ("mapping@3", "mapping@4")
        )
        if coverage == "complete" and state in ("pending", "unmatched"):
            error(
                path + "/state", "coverage", "有待核或未匹配项时用 partial 并说明缺口。"
            )
        if unavailable and state not in ("excluded", "pending"):
            error(
                path + "/state",
                "database",
                "库不可用或不符时用 pending，保留查询缺口。",
            )

    if data["type"] in ("mapping@3", "mapping@4"):
        _check_adoption(data, meta, error)
        if data["type"] == "mapping@4":
            rows = {r["id"]: r for r in data["data"]["items"]}
            _check_fulfillment(rows, error)
            _check_totals(rows, error)

    if coverage == "no_data" and not reuse and meta.get("source_ids"):
        allowed = set(meta["source_ids"])
        if not any(
            sid in allowed and locator.strip()
            for sid, _, locator in (ref.partition("#") for ref in data["evidence"])
        ):
            error(
                "/evidence",
                "reference",
                "无数据也需至少一条本轮资料ID#查证范围及结果。",
            )
    if coverage == "no_data" and scope:
        error("/coverage", "coverage", "已绑定待处置清单行，不能以无数据代替逐行说明。")
    if coverage == "complete" and (missing := scope - handled):
        sample = "、".join(sorted(missing)[:5])[:250]
        error(
            "/coverage",
            "coverage",
            f"缺少 {len(missing)} 条清单行的处置记录，如 {sample}。",
        )


def _check_inventory(row, source, scope, path, error):
    if "selected" in row and (
        row["inventory_id"] not in scope
        or source.get("state", "known") != "known"
        or source.get("role") in ("parameter", "observation")
        or source.get("exchange") == "internal"
    ):
        error(
            path + "/inventory_id",
            "mapping",
            "限选已知量且在所选口径内的对外交换，参数、原始观测与内部流不计入。",
        )
    for field in ("quantity", "unit"):
        if field in source and row[field] != source[field]:
            error(
                path + "/" + field,
                "adoption",
                "保留清单采用量与原单位，换算另填 conversion。",
            )


def _finite(value, path, error):
    if isinstance(value, float) and not math.isfinite(value):
        error(path, "finite", "数量必须为有限数字。")


def _check_evidence(row, counted, path, error, *, current):
    inventory_id = row.get("inventory_id")
    sources = set()
    amount_refs = set()
    fields = set()
    derived_amount = False
    for j, trace in enumerate(row["trace"]):
        ref = trace.get("ref")
        pointer = f"{path}/trace/{j}"
        if trace["origin"] == "derived" and "quantity" in trace["fields"]:
            derived_amount = True
        if trace["origin"] == "tool":
            fields.update(trace["fields"])
        if trace["origin"] == "inventory" and ref != inventory_id:
            error(pointer + "/ref", "reference", "清单引用必须对应本行 inventory_id。")
        if trace["origin"] != "source":
            continue
        sources.add(ref)
        raw = trace["raw"]
        _finite(raw["value"], pointer + "/raw/value", error)
        if "quantity" in trace["fields"]:
            amount_refs.add(ref)
            if (
                current
                and row["quantity"] is not None
                and isinstance(raw["value"], str)
            ):
                error(
                    pointer + "/raw/value",
                    "adoption",
                    "直接采用的用量须照录数值和原单位，文字另列。",
                )
            if isinstance(raw["value"], (int, float)) and (
                raw["value"] != row["quantity"] or raw.get("unit") != row["unit"]
            ):
                error(pointer + "/raw", "adoption", "直接采用的量和单位须与原值相同。")
    if not inventory_id and not sources:
        error(
            path + "/trace",
            "reference",
            "未引用标准清单时须记录 source 的完整资料ID#定位及原值。",
        )
    if (
        not inventory_id
        and row["quantity"] is not None
        and not (amount_refs or derived_amount)
    ):
        error(
            path + "/trace",
            "evidence",
            "已采用的数量须有 fields 含 quantity 的原始读数或推算记录。",
        )
    if (
        not inventory_id
        and "selected" in row
        and row.get("adoption", {}).get("status") != "held"
    ):
        # Distinct flows can share a table. Repeating one flow at the same
        # quantity locator needs a more precise citation, not another count.
        for ref in sorted(amount_refs or sources):
            key = (ref.strip(), row["flow"].strip(), row["quantity"], row["unit"])
            if key in counted:
                error(
                    path + "/trace",
                    "duplicate",
                    "同一原值位置和流已计入，请核对或细化定位。",
                )
            counted.add(key)
    if "selected" in row and "selected" not in fields:
        error(
            path + "/trace",
            "evidence",
            "选定过程须附 fields 含 selected 的工具检索依据。",
        )
    if row["state"] == "unmatched" and not fields.intersection({"state", "candidates"}):
        error(
            path + "/trace",
            "evidence",
            "未匹配须给出检索范围与结果引用，尚未查询用 pending。",
        )


def _check_candidates(row, path, error, *, allow_held):
    candidates = {}
    for j, candidate in enumerate(row["candidates"]):
        if candidate["id"] in candidates:
            error(
                f"{path}/candidates/{j}/id", "duplicate", "同一行内候选过程 ID 重复。"
            )
        candidates[candidate["id"]] = candidate
    if "selected" not in row:
        return
    if (
        row.get("role") in ("parameter", "observation")
        or row.get("exchange") == "internal"
    ):
        error(path + "/state", "mapping", "参数、原始观测与内部流不可映射为外购。")
    selected = candidates.get(row["selected"])
    if not selected:
        error(path + "/selected", "reference", "选定项不在本行候选中。")
        return
    if conversion := row.get("conversion"):
        _finite(conversion["quantity"], path + "/conversion/quantity", error)
    if allow_held and not conversion and row["adoption"]["basis"] == "unknown":
        return
    if "unit" in selected and selected["unit"] != (conversion or row)["unit"]:
        error(
            path + "/conversion",
            "unit",
            "折算单位应对应所选过程单位，单位不同须另记换算。",
        )


def _check_adoption(data, meta, error):
    """Validate declarations without inferring chemistry, geography or system boundaries."""
    rows = {row["id"]: row for row in data["data"]["items"]}
    basis = data.get("reference_flow")
    inventory_basis = meta.get("inventory_basis")
    if inventory_basis:
        if (
            not basis
            or basis["ref"] != "inventory#/reference_flow"
            or any(
                basis[field] != inventory_basis[field]
                for field in ("quantity", "unit", "name")
            )
        ):
            error(
                "/reference_flow",
                "reference",
                "保留所选清单的交付基准和 inventory#/reference_flow 引用。",
            )
    elif basis and not calculated_basis(data):
        sid, _, where = basis["ref"].partition("#")
        if sid not in meta.get("source_ids", []) or not where.strip():
            error(
                "/reference_flow/ref",
                "reference",
                "请引原件 ID#位置，推算基准可引本轮 calculation_id。"
                if data["type"] == "mapping@4"
                else "产出基准须引用本轮原件 ID#位置。",
            )
    if basis:
        _finite(basis["quantity"], "/reference_flow/quantity", error)

    for i, row in enumerate(data["data"]["items"]):
        path = f"/data/items/{i}"
        derived = 0
        for t, trace in enumerate(row["trace"]):
            ptr = f"{path}/trace/{t}"
            if trace["origin"] == "derived" and "quantity" in trace["fields"]:
                derived += 1
                if not trace.get("calculation_id"):
                    error(
                        ptr,
                        "calculation",
                        "推算原始采用量须附计算回执。供方折算请用 conversion.quantity。",
                    )
            elif trace.get("calculation_id"):
                error(ptr, "calculation", _RECEIPT_PLACEMENT)
            if (
                trace["origin"] == "derived"
                and "conversion.quantity" in trace["fields"]
            ):
                if trace["formula"] != row.get("conversion", {}).get("formula"):
                    error(ptr, "calculation", "折算推导须对应 conversion.formula。")
        if derived > 1:
            error(path + "/trace", "calculation", "只能采用一条主量推算。")
        decision = row.get("adoption")
        if decision is None:
            continue
        ptr = path + "/adoption"
        ready = decision["status"] == "ready"
        if ready and (
            decision["basis"] == "unknown"
            or decision["boundary"] != "clear"
            or decision.get("transport_review") == "unresolved"
        ):
            error(ptr, "hold", "口径未明或边界存在重叠风险，请用 held 并记录缺口。")
        if not ready and data["coverage"] == "complete":
            error(ptr + "/status", "coverage", "有暂缓项时用 partial 并说明缺口。")
        if ready and data["context"].get("database_status") != "available":
            error(
                "/context/database_status", "database", "未确认数据库可用，不能计入。"
            )
        if (decision["basis"] == "converted") != ("conversion" in row):
            error(
                ptr + "/basis",
                "calculation",
                "converted 必须且仅能对应一条有回执的 conversion，同单位不同口径也须换算。",
            )
        if ready and not decision.get("basis_quote"):
            error(
                ptr + "/basis_quote",
                "evidence",
                "计入前摘录供方回执中支持计量判断的流名或定义原文。",
            )
        if not any(
            t["origin"] == "tool"
            and "selected" in t["fields"]
            and t.get("ref") == decision["provider_receipt_id"]
            for t in row["trace"]
        ):
            error(
                path + "/trace", "reference", "选定项的 tool.ref 需照录供方回执编号。"
            )
        for other in decision.get("related_ids", []):
            if other not in rows or other == row["id"]:
                error(
                    ptr + "/related_ids",
                    "forward_link" if other not in rows else "reference",
                    "相关行须指向本次映射中的其他行 ID。",
                )
            elif (
                decision["boundary"] != "clear"
                and rows[other].get("adoption", {}).get("status") == "ready"
            ):
                error(
                    ptr + "/related_ids",
                    "hold",
                    "重叠区段尚未排清，相关行也应暂缓，或改选边界明确的过程。",
                )
        candidate = next(
            (c for c in row["candidates"] if c["id"] == row["selected"]), None
        )
        if candidate and not (candidate.get("flow_id") and candidate.get("unit")):
            error(
                path + "/candidates",
                "reference",
                "选定候选须记录实际 flow_id 和过程单位。",
            )


def _check_totals(rows, error):
    """Only declared aggregate links establish overlap. Equal amounts do not."""
    if not any("parent_id" in row for row in rows.values()):
        return
    order = TopologicalSorter()
    paths = {}
    for i, (key, row) in enumerate(rows.items()):
        path = paths[key] = f"/data/items/{i}/parent_id"
        if parent := row.get("parent_id"):
            if parent not in rows:
                error(path, "forward_link", "直属合计行须存在于本次映射中。")
                continue
            order.add(key, parent)
    charged = {}
    try:
        for key in order.static_order():
            row = rows[key]
            ancestor = charged.get(row.get("parent_id"))
            if row.get("adoption", {}).get("status") == "ready":
                if ancestor:
                    error(
                        paths[key],
                        "duplicate",
                        f"合计 {ancestor} 与下级 {key} 不能同时计入。请只保留一个计量层级。",
                    )
                charged[key] = key
            elif ancestor:
                charged[key] = ancestor
    except CycleError:
        error("/data/items", "cycle", "合计与明细不能自引或循环引用。")


def _check_fulfillment(rows, error):
    """Absence of a duplicate neither establishes nor waives a requested service."""
    links = {}
    for i, row in enumerate(rows.values()):
        a = row.get("adoption")
        if not a:
            continue
        path = f"/data/items/{i}/adoption"
        status, scope = a["status"], a["fulfillment"]
        other = a.get("covered_by")
        if (scope == "separate") != bool(other):
            error(
                path + "/covered_by", "scope", "另行覆盖须且仅须指定一条补足服务的行。"
            )
        if scope == "included" and not a.get("scope_quote"):
            error(
                path + "/scope_quote",
                "scope",
                "供方覆盖须引用查库原文。不能证实时填 unknown 并暂缓。",
            )
        if scope != "included" and "scope_quote" in a:
            error(path + "/scope_quote", "scope", "仅在供方包含所需环节时填写。")
        if scope in ("unknown", "missing") and status == "ready":
            error(path, "hold", "尚未证明覆盖计划所需的环节，请暂缓计入。")
        if other:
            linked = rows.get(other)
            if linked is None or other == row["id"]:
                error(
                    path + "/covered_by",
                    "forward_link" if linked is None else "scope",
                    "补足环节须指向另一条存在的行。",
                )
            elif (
                status == "ready"
                and linked.get("adoption", {}).get("status") != "ready"
            ):
                error(
                    path + "/covered_by", "hold", "依赖的补足行未计入，不能视为已覆盖。"
                )
            links[row["id"]] = other
    done = set()
    for key in links:
        path_ids = set()
        while key in links and key not in done:
            if key in path_ids:
                error("/data/items", "scope", "服务覆盖相互循环，须明确实际提供者。")
                return
            path_ids.add(key)
            key = links[key]
        done.update(path_ids)
