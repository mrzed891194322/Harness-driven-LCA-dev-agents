"""Check adopted evidence in the current workspace before committing a mapping.

The tool services alone issue receipts. A receipt attests to a query or to an
arithmetic result, not to the researcher's system boundary or interpretation.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from . import calculations, receipt_references
from .cell_evidence import literal_key
from .mapping import calculated_basis
from .storage import Project, load_json, safe_id

SCOPE_FIELDS = (
    "process_description",
    "reference_description",
    "technology_description",
)
BASIS_FIELDS = ("flow_name", "flow_description", *SCOPE_FIELDS)


def directory(project: Project, run: str) -> Path:
    return project._file(f"runs/{safe_id(run)}/providers")


def read_provider(folder: Path, key: str) -> dict:
    if not re.fullmatch(r"provider_[0-9a-f]{24}", key):
        raise ValueError("无效的供方回执编号")
    path = folder / (key + ".json")
    if path.resolve() != path or not path.is_file():
        raise ValueError("本次运行没有该供方回执")
    record = load_json(path)
    if (
        not isinstance(record, dict)
        or record.get("provider_receipt_id") != key
        or record.get("ok") is not True
    ):
        raise ValueError("查库失败或回执编号不符")
    amount = record.get("reference_amount")
    if (
        not isinstance(amount, (int, float))
        or isinstance(amount, bool)
        or amount <= 0
        or not math.isfinite(amount)
    ):
        raise ValueError("供方回执的定量参考无效")
    return record


def _quote_matches(quote, receipt, *, scope=False):
    text = " ".join(quote.split())
    return bool(text) and any(
        text in " ".join((receipt.get(field) or "").split())
        for field in (SCOPE_FIELDS if scope else BASIS_FIELDS)
    )


def _provider_constraint(plan, record):
    """Only enforce explicit purchase constraints. Do not interpret free-text geography."""
    prefix = plan.get("provider_name_prefix", "").strip()
    name = record.get("process_name") or ""
    if prefix and not name.casefold().startswith(prefix.casefold()):
        return f"需供方名称以 {prefix[:85]} 开头，实为 {name[:100] or '未注明'}。请改选或暂缓。"
    place = plan.get("provider_location", "").strip()
    if not place:
        return
    location = record.get("location") or {}
    values = [location[k] for k in ("name", "code", "id") if location.get(k)]
    if not any(place.casefold() == value.casefold() for value in values):
        return f"需供方地区 {place[:60]}，实为 {' / '.join(values)[:100] or '未注明'}。请改选或暂缓。"


def _check_calculation(
    folder,
    row,
    result,
    inventory,
    records,
    path,
    error,
    *,
    conversion,
    basis_sources=None,
):
    """Check all used receipts including intermediate steps and the original amount."""
    # The basis stores only a receipt reference. The formula is already preserved
    # in the archived calculation. Row conversions still have to match it exactly.
    basis = basis_sources is not None
    ref_field = "ref" if basis else "calculation_id"
    key = result[ref_field]
    fields = ("quantity", "unit") if basis else ("formula", "quantity", "unit")
    pending = [(key, None, path)]
    seen = set()
    original = False
    # A conversion can consume a derived amount by ID. Its individual source
    # operands need not have the same value as the derived amount.
    adopted = {
        trace["calculation_id"]
        for trace in row.get("trace", [])
        if "calculation_id" in trace and "quantity" in trace["fields"]
    }
    while pending:
        rid, operand, location = pending.pop()
        try:
            rec = (
                records[rid]
                if rid in seen
                else calculations.read_record(folder, rid, verify_precision=True)
            )
            if operand is not None and not calculations.matches_operand(operand, rec):
                error(location, "calculation", "请采用上一步的未舍入输入值及单位。")
                return
            if rid in seen:
                continue
            seen.add(rid)
            inputs = rec["inputs"]
            if (
                not isinstance(inputs, list)
                or not inputs
                or not all(isinstance(t, dict) for t in inputs)
            ):
                error(
                    path,
                    "calculation",
                    "请用具名 inputs 记录计算输入及其单位，勿只写数字公式。",
                )
                return
            for field in fields:
                if key == rid and rec[field] != result[field]:
                    error(
                        path + "/" + field,
                        "calculation",
                        "交付基准的数量和单位须与本轮计算回执一致。"
                        if basis
                        else "数量、单位和公式须与本轮计算回执一致。",
                    )
            records[rid] = rec
            for idx, item in enumerate(inputs):
                if upstream := item.get("calculation_id"):
                    if conversion and upstream in adopted:
                        if any(item[k] != row[k] for k in ("quantity", "unit")):
                            error(
                                f"/calculations/{rid}/inputs/{idx}",
                                "calculation",
                                "主量回执链接使用未舍入数值。请核对采用量与原单位，需精确折算时保留未舍入主量。",
                            )
                            return
                        original = True
                    pending.append(
                        (upstream, item, f"/calculations/{rid}/inputs/{idx}")
                    )
                    continue
                if basis:
                    sid, _, locator = item.get("ref", "").partition("#")
                    if (
                        item.get("item_id")
                        or sid not in basis_sources
                        or not locator.strip()
                    ):
                        error(
                            f"/calculations/{rid}/inputs/{idx}/ref",
                            "reference",
                            "推算交付基准的原始输入须引用本轮资料完整 ID#位置。无原件的假设请在说明中保留，勿虚构出处。",
                        )
                    continue
                if item.get("item_id") and inventory:
                    linked = inventory.get(item["item_id"])
                    if (
                        not linked
                        or linked.get("state") != "known"
                        or any(linked.get(k) != item[k] for k in ("quantity", "unit"))
                    ):
                        error(
                            path,
                            "calculation",
                            "计算输入 item_id、数量或单位与只读清单不符。",
                        )
                if item["quantity"] == row["quantity"] and item["unit"] == row["unit"]:
                    original = True
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            error(
                path + "/" + ref_field,
                "calculation",
                "计算回执无效或不在本轮工作区，请重新计算。",
            )
            return
    if conversion and not original:
        error(
            path,
            "calculation",
            "供方折算的具名输入须包含原始采用量及原单位。推算主量可在 inputs 中直接引用该行的 calculation_id。",
        )


def _source_reuse(rows, records):
    """Flag possible overlap without deciding how a shared reading is allocated."""
    direct = {}
    calculated = []
    warnings = []

    def note(i, other):
        if len(warnings) < 10:
            warnings.append(
                dict(
                    code="shared_amount",
                    path=f"/data/items/{i}",
                    message=f"本行与 /data/items/{other} 共用原始用量。请核对主项是否已含分项，或说明共用定额的独立适用范围。",
                )
            )

    for i, row in enumerate(rows):
        if row.get("adoption", {}).get("status") != "ready":
            continue
        unit = row.get("conversion", row)["unit"]
        for trace in row["trace"]:
            if "quantity" not in trace["fields"]:
                continue
            if trace["origin"] == "source":
                key = (literal_key(trace["ref"]), row["quantity"], row["unit"], unit)
                other = direct.setdefault(key, {}).setdefault(row["selected"], i)
                if other != i:
                    note(i, other)
            elif trace["origin"] == "derived":
                calculated.append((i, trace["calculation_id"], unit))

    # Look for a separately counted component derived from an already charged
    # source amount. Different physical units (e.g. transport) are not evidence.
    for i, calc, unit in calculated:
        if not direct or len(warnings) >= 10:
            break
        pending, seen = [calc], set()
        while pending:
            rid = pending.pop()
            if rid in seen:
                continue
            seen.add(rid)
            for arg in records[rid]["inputs"]:
                if upstream := arg.get("calculation_id"):
                    pending.append(upstream)
                elif isinstance(ref := arg.get("ref"), str):
                    key = (literal_key(ref), arg["quantity"], arg["unit"], unit)
                    if other_rows := direct.get(key):
                        other = next(iter(other_rows.values()))
                        if other == i:
                            continue
                        note(i, other)
                        pending.clear()
                        break
    return warnings


def collect(project, run, data, metadata, calculations_used, export):
    """Called under the delivery lock, also used by non-committing preflight."""
    errors = []

    def error(path, code, message):
        if len(errors) < 40:
            errors.append(dict(path=path, code=code, message=message))

    providers = {}
    accounting = []
    scope_warnings = []
    inventory = metadata.get("inventory_rows", {})
    required_type = metadata.get("process_type")
    if basis := calculated_basis(data):
        _check_calculation(
            calculations.directory(project, run),
            basis,
            basis,
            inventory,
            calculations_used,
            "/reference_flow",
            error,
            conversion=False,
            basis_sources=set(metadata.get("source_ids", [])),
        )
    for index, row in enumerate(data["data"]["items"]):
        path = f"/data/items/{index}"
        for j, trace in enumerate(row["trace"]):
            if "calculation_id" in trace:
                _check_calculation(
                    calculations.directory(project, run),
                    row,
                    {**trace, "quantity": row["quantity"], "unit": row["unit"]},
                    inventory,
                    calculations_used,
                    f"{path}/trace/{j}",
                    error,
                    conversion=False,
                )
        adoption = row.get("adoption")
        if not adoption:
            continue
        key = adoption["provider_receipt_id"]
        try:
            if key not in providers:
                providers[key] = read_provider(directory(project, run), key)
        except (OSError, ValueError, TypeError, KeyError):
            error(
                path + "/adoption/provider_receipt_id",
                "provider",
                "须使用本轮 inspect_provider 成功回执，续跑请重新查证。无回执时用 pending。",
            )
            continue
        record = providers[key]
        candidate = next(c for c in row["candidates"] if c["id"] == row["selected"])
        if (candidate["id"], candidate["flow_id"], candidate["unit"]) != (
            record.get("process_id"),
            record.get("flow_id"),
            record.get("unit"),
        ):
            error(
                path + "/selected",
                "provider",
                "所选过程、参考流或供方单位与实际回执不符。",
            )
        if "basis_quote" in adoption and not _quote_matches(
            adoption["basis_quote"], record
        ):
            error(
                path + "/adoption/basis_quote",
                "provider",
                "引文与供方回执中可核实的原文不符。",
            )
        if "scope_quote" in adoption and not _quote_matches(
            adoption["scope_quote"], record, scope=True
        ):
            error(
                path + "/adoption/scope_quote",
                "scope",
                "覆盖引文须来自所选供方的过程、技术或参考交换说明。",
            )
        if "conversion" in row:
            _check_calculation(
                calculations.directory(project, run),
                row,
                row["conversion"],
                inventory,
                calculations_used,
                path + "/conversion",
                error,
                conversion=True,
            )
        if adoption["status"] != "ready":
            continue
        if row.get("exchange", "external") == "external":
            if reason := _provider_constraint(metadata.get("plan_fields", {}), record):
                error(path + "/selected", "provider", reason)
                continue
        if required_type and record.get("process_type") != required_type:
            error(
                path + "/adoption/provider_receipt_id",
                "process_type",
                f"供方回执须确认过程类型为 {required_type} 才可计入。",
            )
            continue
        transport = record.get("transport_inputs") or {}
        if transport.get("status") != "none_detected" and adoption.get(
            "transport_review"
        ) not in ("unrelated", "distinct"):
            error(
                path + "/adoption/transport_review",
                "hold",
                "存在运输输入或证据不全。说明其与单列服务无关或区段互斥，未确认时用 held。",
            )
        if (
            adoption.get("related_ids")
            and transport.get("status") == "detected"
            and adoption.get("transport_review") != "distinct"
        ):
            error(
                path + "/adoption/transport_review",
                "hold",
                "有相关行和运输输入时，须确认区段互斥并注明依据，否则暂缓。",
            )
        if adoption.get("fulfillment") == "included" and len(scope_warnings) < 10:
            clipped = [k for k in SCOPE_FIELDS if record.get(k + "_truncated") is True]
            if clipped:
                scope_warnings.append(
                    dict(
                        code="scope_truncated",
                        path=path + "/adoption/scope_quote",
                        message=f"{row['id']} 的供方回执 {', '.join(clipped)} 已截断，请核实服务覆盖范围。",
                    )
                )
        amount = row.get("conversion", row)
        accounting.append(
            dict(
                id=row["id"],
                process_id=candidate["id"],
                flow_id=candidate["flow_id"],
                quantity=amount["quantity"],
                unit=amount["unit"],
                provider_receipt_id=key,
            )
        )
    if not errors and data["type"] == "mapping@4":
        _archive_references(project, run, data, providers, calculations_used, error)
        for i, row in enumerate(data["data"]["items"]):
            for j, t in enumerate(row["trace"]):
                if t["origin"] != "tool" or "candidates" not in t["fields"]:
                    continue
                rec = providers.get(t.get("ref"))
                if rec and not any(
                    c["id"] == rec["process_id"]
                    and all(c.get(k) in (None, rec.get(k)) for k in ("unit", "flow_id"))
                    for c in row["candidates"]
                ):
                    error(
                        f"/data/items/{i}/trace/{j}/ref",
                        "provider",
                        "备选回执须对应本行候选过程、参考流和单位。",
                    )
    if not errors:
        if data["type"] == "mapping@4":
            warnings = scope_warnings + _source_reuse(
                data["data"]["items"], calculations_used
            )
            if warnings:
                export["mapping_warnings"] = warnings
        export["accounting"] = accounting
        if providers:
            export["provider_receipts"] = providers
    return errors


def _archive_references(project, run, data, providers, records, error):
    """Retain cited alternatives and their dependencies, never the entire query history."""
    cited = set(receipt_references.citations(data, skip_context=True))
    keys = {key for key in cited if key.startswith("calc_")}
    verified, missing = receipt_references.resolve(
        calculations.directory(project, run), keys, records
    )
    records.update(verified)
    for key in sorted(cited - keys - providers.keys()):
        try:
            providers[key] = read_provider(directory(project, run), key)
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            missing[key] = "unavailable"
    for key in sorted(missing):
        error(
            "/evidence",
            "reference",
            f"缺少本轮被引用的有效回执 {key}，请重查或更正引用。",
        )
