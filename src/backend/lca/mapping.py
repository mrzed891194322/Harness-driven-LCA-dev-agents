"""Cross-check mapping@2 against its own evidence and any bound inventory.

The host supplies inventory metadata. A model's tool reference documents a
query, but this check does not access or authenticate a database.
"""

import math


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
        _check_evidence(row, counted, path, error)
        _check_candidates(row, path, error)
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
        or source.get("role") == "parameter"
        or source.get("exchange") == "internal"
    ):
        error(
            path + "/inventory_id",
            "mapping",
            "限选已知量且在所选口径内的对外交换，参数与内部流不计入。",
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


def _check_evidence(row, counted, path, error):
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
    if not inventory_id and "selected" in row:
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


def _check_candidates(row, path, error):
    candidates = {}
    for j, candidate in enumerate(row["candidates"]):
        if candidate["id"] in candidates:
            error(
                f"{path}/candidates/{j}/id", "duplicate", "同一行内候选过程 ID 重复。"
            )
        candidates[candidate["id"]] = candidate
    if "selected" not in row:
        return
    if row.get("role") == "parameter" or row.get("exchange") == "internal":
        error(path + "/state", "mapping", "参数与内部流不能重复映射为外购。")
    selected = candidates.get(row["selected"])
    if not selected:
        error(path + "/selected", "reference", "选定项不在本行候选中。")
        return
    if conversion := row.get("conversion"):
        _finite(conversion["quantity"], path + "/conversion/quantity", error)
    if "unit" in selected and selected["unit"] != (conversion or row)["unit"]:
        error(
            path + "/conversion",
            "unit",
            "折算单位应对应所选过程单位，单位不同须另记换算。",
        )
