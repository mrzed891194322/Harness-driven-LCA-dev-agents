"""Build mapping rows from bound inputs and receipts. Never choose a provider or infer scope."""

from __future__ import annotations

import re
from copy import deepcopy

from . import calculations, mapping_receipts


class InvalidArguments(ValueError):
    """Conflicting tool arguments, independent of the quality of the evidence."""


def _object(**fields):
    return dict(type="object", properties=fields, additionalProperties=False)


def _choices(*values):
    return {"type": "string", "enum": list(values)}


_TEXT = {"type": "string", "pattern": r"\S"}
_LINE = {"type": "integer", "minimum": 1}
_CALC = {"type": "string", "pattern": "^calc_[0-9a-f]{24}$"}
_PROVIDER = {"type": "string", "pattern": "^provider_[0-9a-f]{24}$"}
PROCESS_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_PROCESS_HINT = "本地前景工序代号（如 GR、ML、HT），不要填 openLCA 数据库过程 UUID。"


OPERATIONS = frozenset(
    {
        "map_item",
        "map_record",
        "map_candidates",
        "map_select",
        "map_defer",
        "map_summary",
    }
)


def descriptors(aliases, schema, mode="legacy", *, bound=False, allow_choice=False):
    definitions = schema["$defs"]
    adoption = definitions["adoption"]["properties"]
    state = definitions["row"]["properties"]["state"]
    database = schema["properties"]["context"]["properties"]["database_status"]
    observation: dict = dict(
        _object(
            source=_choices(*aliases) if aliases else _TEXT,
            cell={**_TEXT, "description": "工作表!单元格，自动取值，省略 value。"},
            quote={
                **_TEXT,
                "description": "给定 line 时可省略，否则摘录含读数的唯一原句。",
            },
            line=_LINE,
            end_line=_LINE,
            value={"type": "number", "description": "文本中实际读数，后接 unit。"},
            unit={
                **_TEXT,
                "description": "原件读数单位（如 kWh、kg、t）；填 value 时必填。",
            },
            field={
                **_TEXT,
                "description": "首个直接读数省略 field。单位只填 unit。辅助观察才填 field。",
            },
        ),
        required=["source"],
    )
    legacy = {
        "map_item": (
            "按行记录用量、补充候选或选择供方，改选须传 replace=true。",
            dict(
                _object(
                    id=_TEXT,
                    flow=_TEXT,
                    inventory_id=_TEXT,
                    reason=_TEXT,
                    observations={"type": "array", "items": observation, "minItems": 1},
                    calculation_id=_CALC,
                    conversion_id=_CALC,
                    state=_choices(*state["enum"]),
                    alternatives={
                        "type": "array",
                        "minItems": 1,
                        "items": dict(
                            _object(receipt=_PROVIDER, reason=_TEXT),
                            required=["receipt", "reason"],
                        ),
                    },
                    provider_receipt_id=_PROVIDER,
                    basis_quote=_TEXT,
                    basis_reason=_TEXT,
                    boundary=_choices(*adoption["boundary"]["enum"]),
                    boundary_reason=_TEXT,
                    fulfillment=_choices(*adoption["fulfillment"]["enum"]),
                    scope_quote=_TEXT,
                    covered_by=_TEXT,
                    transport_review=_choices(*adoption["transport_review"]["enum"]),
                    related_ids={"type": "array", "items": _TEXT, "uniqueItems": True},
                    hold={"type": "boolean"},
                    replace={"type": "boolean"},
                ),
                required=["id"],
            ),
        ),
        "map_summary": (
            "汇总缺口、查库状态和交付基准，传 gaps 替换旧列表，确认缺口全部解决后传 gaps=[] 清空。",
            _object(
                database_status=_choices(*database["enum"]),
                gaps={"type": "array", "items": _TEXT},
                evidence={"type": "array", "minItems": 1, "items": _TEXT},
                reference_flow=dict(
                    _object(name=_TEXT, observation=observation, calculation_id=_CALC),
                    required=["name"],
                    description="计划的交付基准，原件 observation 或推算 calculation_id 二选一。推算基准的原始 inputs.ref 用完整资料 ID#位置。",
                ),
                no_data={"type": "boolean"},
            ),
        ),
    }

    props = legacy["map_item"][1]["properties"]
    # A frozen draft keeps the operations understood by its output schema.
    if not bound and "parent_id" in definitions["row"]["properties"]:
        props["parent_id"] = {
            **_TEXT,
            "description": "仅同一需求的分项或小计填写，指向本映射的直属合计行 ID。",
        }
    if "process" in definitions["row"]["properties"]:
        props["process"] = {**_TEXT, "description": _PROCESS_HINT}
        props["exchange"] = _choices("external", "waste")
    if mode == "legacy":
        return legacy
    # Do not expose the composite row editor on compact or proposal-only roles.

    def fields(*keys, required, **extra) -> dict:
        return dict(_object(**{k: props[k] for k in keys}, **extra), required=required)

    def existing(*keys, required, **extra):
        form = fields("id", *keys, required=required, **extra)
        form["properties"]["id"] = {
            **_TEXT,
            "description": "已有映射行 id，不是行序号、流名或过程编号。",
        }
        if bound:
            form["properties"]["inventory_id"] = {
                **_TEXT,
                "description": "原清单行 ID，与 id 二选一。",
            }
        else:
            form["required"].append("id")
        return form

    tools: dict[str, tuple[str, dict]] = {
        "map_candidates": (
            "只补备选，单个用 receipt 和 reason，多个用 alternatives。",
            existing("alternatives", "reason", receipt=_PROVIDER, required=[]),
        )
    }
    if mode == "candidates":
        return tools
    source_fields = (
        ["inventory_id"] if bound else ["flow", "observations", "calculation_id"]
    )
    if "parent_id" in props:
        source_fields.append("parent_id")
    if "process" in props:
        source_fields.extend(["process", "exchange"])
    tools["map_record"] = (
        "从 inventory_id 带入用量和来源，省略 id 时沿用清单行 ID。"
        if bound
        else "按 observations 记录原件用量，推算主量传 calculation_id。",
        fields(
            "id",
            "reason",
            *source_fields,
            "replace",
            state={
                **_choices("pending", "excluded"),
                "description": (
                    "仅排除传 'excluded' 或单独暂缓传 'pending'；附 choice 时必须省略。"
                ),
            },
            required=["inventory_id", "reason"]
            if bound
            else ["id", "reason", "flow", "observations"],
        ),
    )
    tools["map_defer"] = (
        "标记暂缓、排除或未匹配，撤销已有选择需 replace=true。",
        existing(
            "reason",
            "replace",
            state=_choices("pending", "excluded", "unmatched"),
            required=["reason"],
        ),
    )
    tools["map_select"] = (
        "按回执选定供方并自动登记候选，改选用 replace=true。",
        existing(
            "fulfillment",
            "covered_by",
            "boundary",
            "transport_review",
            "related_ids",
            "hold",
            "replace",
            receipt=_PROVIDER,
            reason={
                **_TEXT,
                "description": "说明计量与边界，自动填入 basis_reason 和 boundary_reason。",
            },
            conversion_id={
                **_CALC,
                "description": "同口径可自动换算单位，口径不同须给出具名计算回执。",
            },
            basis_quote={
                **_TEXT,
                "description": "计量原文或 @"
                + "、@".join(mapping_receipts.BASIS_FIELDS),
            },
            scope_quote={
                **_TEXT,
                "description": "仅 included，覆盖原文或 @"
                + "、@".join(mapping_receipts.SCOPE_FIELDS),
            },
            state=_choices("matched", "proxy"),
            required=["receipt", "state", "reason", "boundary", "fulfillment"],
        ),
    )
    tools["map_summary"] = legacy["map_summary"]
    if not bound and "process" in props:
        # Keep the original evidence form for sheets, conversions and multiple observations.
        record = tools["map_record"][1]
        # Check the single vs. batch shape before editing. Keep both on one
        # operation without duplicating the full observation/selection grammar.
        record.pop("required")
        record["properties"].update(
            {
                k: observation["properties"][k]
                for k in ("source", "line", "value", "unit")
            },
            unknown={
                "type": "boolean",
                "description": (
                    "仅原件无数值缺量时传 true（省略 value 和 unit）；有数值时省略。"
                ),
            },
            flow={**_TEXT, "description": "材料或能源名称，不填数据库 ID。"},
        )
        parts = record["properties"]
        if "observations" in parts:
            parts["observations"] = {
                **parts["observations"],
                "description": (
                    "仅多笔读数或工作表 cell 时使用；"
                    "单笔文本读数已在顶层填 source、line、value、unit 时请省略 observations。"
                ),
            }
        if "process" in parts:
            parts["process"] = {**parts["process"], "description": _PROCESS_HINT}
        parts["rows"] = dict(
            type="array",
            minItems=1,
            maxItems=20,
            description=(
                "批量登记多行。有数值读数每行依次填 id、process、flow、source、"
                "line、value、unit、reason（附 choice 时省略 state 和 unknown）。"
            ),
            items=dict(
                _object(
                    **{
                        k: parts[k]
                        for k in (
                            "id",
                            "process",
                            "flow",
                            "source",
                            "line",
                            "value",
                            "unit",
                            "unknown",
                            "reason",
                            "exchange",
                            "state",
                        )
                    }
                ),
                required=["id", "process", "flow", "source", "line"],
            ),
        )
        tools["map_record"] = (
            "外购或废物，填 id、process、flow、source、line、value、unit、reason。多行放 rows，每行给 reason。"
            + ("同一供方可附 choice 共用选用理由。" if allow_choice else ""),
            record,
        )
        selection = tools["map_select"][1]
        selection["required"].remove("id")
        selection["properties"]["basis_quote"]["description"] = (
            "同单位直接匹配可省，默认引用回执流名。"
        )
        if allow_choice:
            select_fields = selection["properties"]
            parts["choice"] = dict(
                _object(
                    **{
                        k: select_fields[k]
                        for k in (
                            "receipt",
                            "state",
                            "reason",
                            "boundary",
                            "fulfillment",
                            "scope_quote",
                            "covered_by",
                            "basis_quote",
                            "transport_review",
                        )
                    }
                ),
                required=selection["required"],
                description="仅同单位。选用条件与 mapping.select 相同。",
            )
        selection["properties"]["ids"] = dict(
            type="array",
            items=_TEXT,
            minItems=1,
            maxItems=20,
            uniqueItems=True,
            description="同一供方、单位及选用理由的多行可用 ids 代替 id，逐行核验。",
        )
        tools["map_summary"] = (
            "复查或补充人工缺口。gaps 替换人工列表，未决行自动跟踪。",
            tools["map_summary"][1],
        )
    if bound:
        tools["map_summary"][1]["properties"].pop("reference_flow")
    return tools


def _observation(control, obs, default) -> dict:
    from .cell_evidence import read_cell
    from .text_evidence import locate

    spec = control.spec
    source = next(
        (
            s
            for i, s in enumerate(spec.get("sources", []), 1)
            if obs["source"] in (s["id"], f"S{i}")
        ),
        None,
    )
    if source is None:
        raise ValueError("请使用已绑定的原件编号。")
    sid = source["id"]
    args = (control.project, spec["metadata"], sid)
    if "cell" in obs:
        if set(obs).intersection(("line", "end_line", "quote", "value")):
            raise InvalidArguments("指定 cell 后自动取值，请省略行号、文本和数值。")
        value = read_cell(*args, obs["cell"])
        ref = sid + "#" + obs["cell"]
    else:
        found = locate(
            *args,
            **{k: obs[k] for k in ("quote", "line", "end_line", "value") if k in obs},
        )
        ref = found["ref"]
        value = obs.get("value", found["quote"])
    field = obs.get("field", default)
    raw: dict = {"value": value}
    if "unit" in obs:
        raw["unit"] = obs["unit"]
    if field == "quantity" and (
        not isinstance(value, (float, int)) or not obs.get("unit")
    ):
        raise ValueError("直接用量须为带单位的数值。")
    return dict(origin="source", actor=control.actor, ref=ref, fields=[field], raw=raw)


def _calc(control, key):
    try:
        rec = calculations.read_record(
            calculations.directory(control.project, control.spec["run_id"]),
            key,
            verify_precision=True,
        )
        if not rec.get("inputs"):
            raise ValueError("missing inputs")
        return {k: rec[k] for k in ("calculation_id", "quantity", "unit", "formula")}
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            "请在本次运行用具名输入计算，提供有效 calculation_id。"
        ) from exc


def _source_row(control, args) -> dict:
    row: dict = dict(id=args["id"], quantity=None, unit=None, candidates=[], trace=[])
    inv = control.spec.get("inputs", {}).get("inventory")
    if inv is not None:
        if set(args).intersection(("calculation_id", "flow")):
            raise ValueError("已绑定清单，原量和名称由 inventory_id 带入。")
        src = next(
            (r for r in inv["data"]["items"] if r["id"] == args.get("inventory_id")),
            None,
        )
        if not src:
            raise ValueError("请提供已绑定清单中的 inventory_id。")
        row.update(
            {
                k: src[k]
                for k in ("quantity", "unit", "flow", "role", "exchange")
                if k in src
            }
        )
        row["inventory_id"] = src["id"]
        row["trace"].append(
            dict(
                origin="inventory",
                actor=control.actor,
                fields=["quantity", "unit", "flow"],
                ref=src["id"],
            )
        )
    else:
        if (
            "inventory_id" in args
            or not args.get("flow")
            or not args.get("observations")
        ):
            raise ValueError("原件行需 flow 和 observations。")
        row["flow"] = args["flow"]
        for field in ("process", "exchange"):
            if field in args:
                row[field] = args[field]
        if "parent_id" in args:
            row["parent_id"] = args["parent_id"]
    calc = args.get("calculation_id")
    direct = False
    for i, obs in enumerate(args.get("observations", [])):
        default = "observation" if inv or calc or i else "quantity"
        trace = _observation(control, obs, default)
        if "quantity" in trace["fields"]:
            if direct or inv or calc:
                raise InvalidArguments(
                    "主量只能有一个来源，其他读数请填写各自的 field。"
                )
            direct = True
            row.update(quantity=trace["raw"]["value"], unit=trace["raw"]["unit"])
        row["trace"].append(trace)
    if calc:
        result = _calc(control, calc)
        row.update(quantity=result["quantity"], unit=result["unit"])
        row["trace"].append(
            dict(
                origin="derived",
                actor=control.actor,
                ref=calc,
                fields=["quantity"],
                calculation_id=calc,
                formula=result["formula"],
            )
        )
    return row


def _candidate(control, row, key, reason, selected):
    try:
        rec = mapping_receipts.read_provider(
            mapping_receipts.directory(control.project, control.spec["run_id"]), key
        )
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise ValueError("请使用本次运行的供方回执编号。") from exc
    pid = rec["process_id"]
    item: dict = dict(
        id=pid,
        name=rec["process_name"],
        flow_id=rec["flow_id"],
        unit=rec["unit"],
        reason=reason,
    )
    if rec.get("flow_name"):
        item["reference_flow"] = rec["flow_name"]
    loc = rec.get("location")
    if isinstance(loc, dict) and loc.get("name"):
        item["geography"] = loc["name"]
    matches = [c for c in row["candidates"] if c["id"] == pid]
    if matches:
        if not selected and row.get("selected") == pid:
            raise ValueError("不能将已选过程作为备选覆盖。")
        if matches[0].get("flow_id") not in (None, item["flow_id"]):
            raise ValueError("同一过程的参考流不一致，请核查。")
        matches[0].update(item)
    else:
        row["candidates"].append(item)
    field = "selected" if selected else "candidates"
    trace = dict(
        origin="tool", actor=control.actor, ref=key, fields=[field], reason=reason
    )
    if trace not in row["trace"]:
        row["trace"].append(trace)
    return rec


def _choose(control, row, args):
    selected = args["provider_receipt_id"]
    rec = _candidate(control, row, selected, args["reason"], True)
    row["selected"] = rec["process_id"]
    if "conversion_id" in args:
        row["conversion"] = dict(
            _calc(control, args["conversion_id"]), ref=args["conversion_id"]
        )
    basis = (
        "converted"
        if "conversion" in row
        else ("same" if args.get("basis_quote") else "unknown")
    )
    if args.get("hold") and basis == "same" and rec["unit"] != row["unit"]:
        basis = "unknown"
    scope = args.get("fulfillment", "unknown")
    boundary = args.get("boundary", "unknown")
    needs_transport = (rec.get("transport_inputs") or {}).get(
        "status"
    ) != "none_detected"
    transport = args.get("transport_review")
    ready = bool(
        not args.get("hold")
        and args.get("basis_quote")
        and scope in ("included", "separate", "not_required")
        and boundary == "clear"
        and args.get("boundary_reason")
        and transport != "unresolved"
        and (not needs_transport or transport)
    )
    row["adoption"] = dict(
        provider_receipt_id=selected,
        status="ready" if ready else "held",
        basis=basis,
        basis_reason=args.get("basis_reason", args["reason"]),
        boundary=boundary,
        boundary_reason=args.get("boundary_reason", args["reason"]),
        fulfillment=scope,
        **{
            k: args[k]
            for k in (
                "basis_quote",
                "related_ids",
                "transport_review",
                "covered_by",
                "scope_quote",
            )
            if k in args
        },
    )
    if not ready:
        if not args.get("basis_quote"):
            return "缺计量依据，核实后补 basis_quote。"
        if boundary != "clear" or scope in ("unknown", "missing"):
            return "边界或覆盖未核实，补证或保留暂缓。"
        if needs_transport and not transport or transport == "unresolved":
            return "运输可能重复，核实后补 transport_review。"
        return "已暂缓，确认依据后再改选。"


def _validation_error(problem, rows, index=None):
    path = problem["path"]
    part, sep, tail = path.removeprefix("/data/items/").partition("/")
    if path.startswith("/data/items/") and part.isdigit():
        i = int(part) if index is None else index
        if i < len(rows):
            path = f"/data/items/{i}{sep}{tail} (id={rows[i].get('id', '?')})"
    return ValueError(f"{path} {problem['message']}")


def _item(control, doc, args, *, replay=False, source_reason=None):
    rows = doc["data"]["items"]
    index = next((i for i, r in enumerate(rows) if r["id"] == args["id"]), None)
    old = rows[index] if index is not None else None
    only_offers = old is not None and set(args) == {"id", "alternatives"}
    change_source = set(args).intersection(
        ("observations", "inventory_id", "calculation_id", "flow", "parent_id")
    )
    if (
        old
        and (change_source or ("selected" in old and not only_offers))
        and not (args.get("replace") or replay)
    ):
        raise ValueError("更换来源或覆盖已选供方须显式 replace=true。")
    if old and not change_source:
        row = deepcopy(old)
        if not only_offers:
            for k in ("selected", "adoption", "conversion"):
                row.pop(k, None)
            for t in row["trace"]:
                if t["origin"] == "tool" and "selected" in t["fields"]:
                    t["fields"] = ["candidates"]
            row["trace"] = [
                t for t in row["trace"] if "conversion.quantity" not in t["fields"]
            ]
    else:
        row = _source_row(control, args)
        if source_reason:
            row["trace"][0]["reason"] = source_reason
    tip = None
    for alt in args.get("alternatives", []):
        if alt["receipt"] == args.get("provider_receipt_id"):
            raise ValueError("备选与本次选定回执须分开。")
        _candidate(control, row, alt["receipt"], alt["reason"], False)
    if not only_offers:
        if "reason" not in args:
            raise ValueError("请给出 reason 说明选择、排除或暂缓的依据。")
        row.update(state=args.get("state", "pending"), reason=args["reason"])
        if row["state"] in ("matched", "proxy"):
            if not args.get("provider_receipt_id") or row["quantity"] is None:
                raise ValueError(
                    "选择供方需要本次回执及明确用量，资料不足请传 pending。"
                )
            tip = _choose(control, row, args)
        elif {
            "provider_receipt_id",
            "conversion_id",
            "basis_quote",
            "basis_reason",
            "boundary",
            "boundary_reason",
            "fulfillment",
            "scope_quote",
            "covered_by",
            "transport_review",
            "related_ids",
            "hold",
        }.intersection(args):
            raise ValueError("选择供方请写 state=matched 或 proxy。")
        elif row["state"] == "pending":
            if row["quantity"] is None:
                tip = "缺本批量，保留缺口。"
            elif "map_select" in control.tools:
                tip = "待选供方，核实后用 mapping.select。"
            else:
                tip = "供方待核。"
    if row["state"] == "unmatched" and not row["candidates"]:
        raise ValueError("查无合适候选请用 edit 补全检索依据，尚未检索请保留 pending。")
    if replay and old and old != row and not args.get("replace"):
        raise ValueError(f"id={row['id']} 内容不同，核对后单行传 replace=true。")
    if index is None:
        index = len(rows)
        rows.append(row)
    else:
        rows[index] = row
    if doc["coverage"] == "no_data":
        doc["coverage"] = "partial"
    # Check this row immediately. Scope links may point to rows the writer will add next.
    trial = dict(doc, data={"items": [row]}, coverage="partial", gaps=["draft"])
    for error in control.validate(trial, draft_row=True):
        raise _validation_error(error, rows, index)
    if row.get("adoption", {}).get("status") != "ready" and row["state"] != "excluded":
        doc["coverage"] = "partial"
    return {
        "id": row["id"],
        "state": row["state"],
        "status": row.get("adoption", {}).get("status"),
        "quantity": row["quantity"],
        "unit": row["unit"],
        "conversion": row.get("conversion"),
        "candidate_count": len(row["candidates"]),
        **(
            {"tips": f"{row['id'][:42]} {tip}"}
            if tip and doc["type"] == "model@1"
            else {}
        ),
    }


def _sync_gaps(doc, rows, args):
    """Only remove system-generated entries. Legacy gaps have unknown ownership."""
    manual = list(args.get("gaps", doc["gaps"]))
    previous = doc.pop("auto_gaps", [])
    if "gaps" not in args:
        for gap in previous:
            if gap in manual:
                manual.remove(gap)
    generated = []
    for row in rows:
        held = row.get("adoption", {}).get("status") == "held"
        if row.get("state") in ("pending", "unmatched") or held:
            label = (
                "供方暂缓"
                if held
                else "数量未知"
                if row.get("quantity") is None
                else "供方待核"
            )
            gap = f"{row['id']} — {label}，{row['reason']}"
            if gap not in manual:
                generated.append(gap)
    if generated:
        doc["auto_gaps"] = generated
    doc["gaps"] = manual + generated


def _summary(control, doc, args, *, refresh=False):
    rows = doc["data"]["items"]
    role = control.spec["agents"][control.actor]
    compact = role.get("controls") is not None or role.get("mapping_tools") == "compact"
    auto = (
        compact
        and doc["type"] == "model@1"
        and "auto_gaps" in control.spec["schema"]["properties"]
    )
    if auto:
        _sync_gaps(doc, rows, args)
    elif compact and "gaps" not in args:
        for r in rows:
            if (
                r.get("state") in ("pending", "unmatched")
                or r.get("adoption", {}).get("status") == "held"
            ):
                line = f"{r['id']} — {r['reason']}"
                if line not in doc["gaps"]:
                    doc["gaps"].append(line)
    ready = sum(r.get("adoption", {}).get("status") == "ready" for r in rows)
    context = doc["context"]
    inferred = (
        compact
        and ready > 0
        and "database_status" not in args
        and context.get("database_status") == "unknown"
    )
    if "database_status" in args:
        if doc["type"] == "model@1" and ready and args["database_status"] == "unknown":
            raise InvalidArguments(
                "已有供方计入。请省略 database_status 由回执核对查询状态。若库不符，请先暂缓相应映射行。"
            )
        context["database_status"] = args["database_status"]
    elif inferred:
        # Provisional only: validate() below reopens all selected receipts under
        # this run before this copy can be saved. This does not identify the DB.
        context["database_status"] = "available"
    for k in ("gaps", "evidence"):
        if k in args and not (auto and k == "gaps"):
            doc[k] = args[k]
    if compact and args.get("no_data") and "evidence" in args:
        sources = control.spec.get("sources", [])
        aliases = {f"S{i}": s["id"] for i, s in enumerate(sources, 1)}
        # Already-qualified IDs take precedence over short aliases.
        aliases.update({s["id"]: s["id"] for s in sources})
        doc["evidence"] = [
            aliases.get(sid, sid) + sep + detail
            for sid, sep, detail in (item.partition("#") for item in args["evidence"])
        ]
    if "reference_flow" in args:
        if "inventory" in control.spec.get("inputs", {}):
            raise ValueError("标准清单的基准由宿主自动带入。")
        basis = args["reference_flow"]
        if ("observation" in basis) == ("calculation_id" in basis):
            raise ValueError("交付基准请在 observation 和 calculation_id 中选一项。")
        if "observation" in basis:
            t = _observation(
                control, {**basis["observation"], "field": "quantity"}, "quantity"
            )
            ref, value, unit = t["ref"], t["raw"]["value"], t["raw"]["unit"]
        else:
            ref = basis["calculation_id"]
            calculation = _calc(control, ref)
            value, unit = calculation["quantity"], calculation["unit"]
        proposed = dict(name=basis["name"], ref=ref, quantity=value, unit=unit)
        if doc["type"] == "model@1" and doc.get("reference_flow") not in (
            None,
            proposed,
        ):
            raise ValueError(
                "已登记交付基准。汇总请省略 reference_flow，修订前核对最终工序。"
            )
        doc["reference_flow"] = proposed
    unresolved = []
    if args.get("no_data"):
        if rows or not doc.get("evidence") or not doc["gaps"]:
            raise ValueError(
                "no_data 仅用于空明细，须传 evidence=['完整资料ID#查证范围及结果'] 和 gaps=['缺口']。"
            )
        doc["coverage"] = "no_data"
    else:
        if not rows:
            raise ValueError("请先建行，确无可交付条目时传 no_data=true。")
        unresolved = [
            r["id"]
            for r in rows
            if r.get("state") in ("pending", "unmatched")
            or r.get("adoption", {}).get("status") == "held"
        ]
        if unresolved and not doc["gaps"]:
            raise ValueError(
                "请在 gaps 中说明待核项及影响范围：" + ", ".join(unresolved[:6])
            )
        doc["coverage"] = "partial" if doc["gaps"] else "complete"
    # During row entry allow forward links. Explicit summary, build and
    # submission all recheck the complete document, including those links.
    problems = control.validate(doc, preparing=True, draft_row=refresh)
    if problems:
        raise _validation_error(problems[0], rows)
    result: dict = dict(coverage=doc["coverage"], rows=len(rows), ready=ready)
    if doc["type"] == "model@1" and doc["coverage"] == "complete":
        result["next"] = (
            "已汇总供方和计量。请 read() 核对工序与交换，调用 build_model() 完成建模和基准计算。"
            if "product_system" not in doc
            else "请核对本次建模回读和求解回执。"
        )
    elif doc["type"] == "model@1":
        result["next"] = (
            "仍有缺口，不调用 build_model。核对主稿和 gaps 后交付已核实部分。"
        )
        if unresolved:
            result["tips"] = "待核行 " + "、".join(unresolved[:4])[:96]
        elif doc["coverage"] == "partial":
            result["tips"] = "复核人工缺口，全部解决后用 gaps=[]。"
    if compact:
        result["database_status"] = context.get("database_status", "unknown")
        if inferred or (
            auto
            and ready
            and context.get("database_status") == "available"
            and "database_status" not in args
        ):
            result["database_status_source"] = "selected_receipts"
            result["database_notice"] = "查询服务可用，库名、版本与系统模型仍须另核。"
    return result


def _receipt_quotes(choice, provider):
    """Resolve field references from the verified provider without guessing scope."""
    for field, allowed in (
        ("basis_quote", mapping_receipts.BASIS_FIELDS),
        ("scope_quote", mapping_receipts.SCOPE_FIELDS),
    ):
        quote = choice.get(field, "")
        if not quote.startswith("@"):
            continue
        cited = quote[1:]
        if cited not in allowed:
            raise InvalidArguments(f"{field} 引用了不支持的回执字段。")
        value = provider.get(cited)
        if (
            not isinstance(value, str)
            or not value.strip()
            or provider.get(cited + "_truncated")
        ):
            raise ValueError(
                f"供方回执 {cited} 缺失或被截断，须核实后摘录 {field}，或保留备选。"
            )
        choice[field] = value
    if (choice["fulfillment"] == "included") != ("scope_quote" in choice):
        raise InvalidArguments(
            "included 需要 scope_quote，引用能证明覆盖的供方过程原文或 @process_description。"
            if choice["fulfillment"] == "included"
            else "仅 included 使用 scope_quote，当前请省略该参数。"
        )
    if (choice["fulfillment"] == "separate") != ("covered_by" in choice):
        raise InvalidArguments(
            "仅 fulfillment=separate 时必须用 covered_by 指定负责补足服务的映射行 ID。"
        )


def _same_direct_observation(args, observations):
    if not isinstance(observations, list) or len(observations) != 1:
        return False
    obs = observations[0]
    if not isinstance(obs, dict):
        return False
    if set(obs) - {"source", "line", "value", "unit", "field"}:
        return False
    if obs.get("field") not in (None, "quantity", "value"):
        return False
    if not {"source", "line", "value", "unit"} <= args.keys():
        return False
    return all(
        obs.get(key, args[key]) == args[key]
        for key in ("source", "line", "value", "unit")
    )


def _record_args(args):
    flow = args.get("flow", "")
    if isinstance(flow, str) and PROCESS_UUID.fullmatch(flow.strip()):
        raise InvalidArguments("flow 用原件中的材料或能源名称，选供方只传 receipt。")
    process = args.get("process", "")
    if isinstance(process, str) and PROCESS_UUID.fullmatch(process.strip()):
        raise InvalidArguments(
            "前景工序 id 请填原件中的工序代号（如 GR、ML、HT），"
            "不能填 openLCA 数据库过程的 UUID。"
        )
    keys = {"source", "line", "value", "unit", "unknown"}
    if keys.intersection(args):
        if "calculation_id" in args:
            raise InvalidArguments("直接读数与 observations 或 calculation_id 请分开。")
        if "observations" in args:
            if not _same_direct_observation(args, args["observations"]):
                raise InvalidArguments(
                    "直接读数与 observations 或 calculation_id 请分开："
                    "单笔文本读数请删去 observations，只保留顶层 source、line、value、unit。"
                )
            args = {k: v for k, v in args.items() if k != "observations"}
        required = {"source", "line", "process"}
        unknown = args.get("unknown", False)
        if unknown and {"value", "unit"}.intersection(args):
            raise InvalidArguments("缺量行请省略 value 和 unit。")
        if not unknown:
            required.update(("value", "unit"))
        if missing := sorted(required - args.keys()):
            if "value" in args and "unit" in missing:
                raise InvalidArguments(
                    f"直接读数已填 value={args['value']}，请紧接 value 补 "
                    '"unit": "kWh"（或 kg 等原件单位）；'
                    "仅原件无数值缺量时才省略 value 并传 unknown=true。"
                )
            raise InvalidArguments(
                "直接读数缺少 " + "、".join(missing) + "。缺量时用 unknown=true。"
            )
        obs = {k: v for k, v in args.items() if k in keys and k != "unknown"}
        if unknown:
            obs["field"] = "flow"
        args = {k: v for k, v in args.items() if k not in keys}
        args["observations"] = [obs]
    for obs in args.get("observations", []):
        if obs.get("unit") and obs.get("field") == obs["unit"]:
            raise InvalidArguments(
                "field 不能填单位。直接用量只传 source、line、value、unit，另填所属工序 process。"
            )
    return args


def _selection(control, doc, args, unit):
    choice = {**args, "boundary_reason": args["reason"]}
    key = choice["provider_receipt_id"] = choice.pop("receipt")
    try:
        provider = mapping_receipts.read_provider(
            mapping_receipts.directory(control.project, control.spec["run_id"]), key
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError("请使用本次运行的供方回执编号。") from exc
    if (
        doc["type"] == "model@1"
        and choice["state"] == "matched"
        and not choice.get("hold")
        and "conversion_id" not in choice
        and unit == provider["unit"]
        and provider.get("flow_name")
        and not provider.get("flow_name_truncated")
    ):
        choice.setdefault("basis_quote", "@flow_name")
    _receipt_quotes(choice, provider)
    return choice, provider["unit"]


def _record_model(control, doc, args):
    """One or more source rows and an optional explicit, shared supply decision."""
    choice = args.get("choice")
    if choice and "map_select" not in control.tools:
        return control.denied()
    batch = "rows" in args
    if batch and set(args) - {"rows", "choice"}:
        if "reason" in args:
            raise InvalidArguments("请把 reason 放进 rows 的每一行。")
        raise InvalidArguments("多行只传 rows 和可选的 choice。")
    entries = (
        args["rows"] if batch else [{k: v for k, v in args.items() if k != "choice"}]
    )
    ids = {e.get("id") for e in entries}
    if len(ids) != len(entries):
        raise InvalidArguments("rows 中每一笔须有独立 id。")
    existing = [r["id"] for r in doc["data"]["items"] if r["id"] in ids]
    if len(existing) != len(set(existing)):
        raise InvalidArguments("主稿已有重复 id，请先核对映射行。")
    if choice:
        if len({e.get("exchange", "external") for e in entries}) > 1:
            raise InvalidArguments("外购和送处理须分别选供方。")
        decision, unit = _selection(control, doc, choice, entries[0].get("unit"))
    results = []
    for index, entry in enumerate(entries):
        if not entry.get("id") or not entry.get("flow"):
            raise InvalidArguments("单行需 id 和 flow，多行传 rows。")
        try:
            part = _record_args(entry)
            if choice:
                if "state" in part:
                    raise InvalidArguments(
                        "附带 choice 选供方时请删去行内 state"
                        "（待核、排除或缺量行请单独登记，不传 choice）。"
                    )
                if entry.get("unknown"):
                    raise InvalidArguments("待核、排除或缺量行单独登记，不传 choice。")
                if unit != entry.get("unit"):
                    raise InvalidArguments(
                        "与供方单位不一致或来源复杂。先登记，再用 mapping.select。"
                    )
                part = {**part, **decision}
            if "reason" not in part:
                field = f"rows[{index}].reason" if batch else "reason"
                raise InvalidArguments(f"请补填 {field}。")
            source_reason = entry.get("reason") if choice else None
            result = _item(control, doc, part, replay=True, source_reason=source_reason)
        except ValueError as exc:
            if f"id={entry['id']}" in str(exc):
                raise
            error = (
                InvalidArguments if isinstance(exc, InvalidArguments) else ValueError
            )
            prefix = (
                f"rows[{index}] (id={entry['id'][:42]})"
                if batch
                else f"id={entry['id'][:42]}"
            )
            raise error(f"{prefix} {exc}") from exc
        results.append(result)
    return {"rows": results} if batch else results[0]


def _select_rows(control, doc, args):
    """One explicit decision, independent evidence per row and one atomic draft write."""
    if {"id", "inventory_id", "conversion_id"}.intersection(args):
        raise InvalidArguments("ids 与单行 id 或换算回执不可混用。")
    ids = args["ids"]
    rows = [r for r in doc["data"]["items"] if r.get("id") in ids]
    if len(rows) != len(ids) or {r["id"] for r in rows} != set(ids):
        raise InvalidArguments("请逐一核对 ids 中的已有映射行编号。")
    if len({(r.get("unit"), r.get("exchange", "external")) for r in rows}) != 1:
        raise InvalidArguments("不同单位或交换类型须分别选择供方。")
    selection = {k: v for k, v in args.items() if k != "ids"}
    results = []
    for key in ids:
        one = _compact(control, doc, "map_select", dict(selection, id=key))
        if one.get("ok") is False:
            return one
        results.append(one)
    return dict(rows=results)


def _compact(control, doc, name, args):
    """Translate one explicit intent. Never manufacture a decision from an offer."""
    rows = doc["data"]["items"]
    if name == "map_record":
        if doc["type"] == "model@1":
            return _record_model(control, doc, args)
        if "id" not in args:
            args = {**args, "id": args["inventory_id"]}
        if args.get("inventory_id") and any(
            r.get("inventory_id") == args["inventory_id"] and r.get("id") != args["id"]
            for r in rows
        ):
            raise ValueError("该清单行已绑定其他映射行，请按已有行 ID 处理。")
        if sum(r.get("id") == args["id"] for r in rows) > 1:
            raise ValueError("行编号重复，请先核对主稿。")
        if any(r.get("id") == args["id"] for r in rows) and not args.get("replace"):
            raise ValueError("该编号已存在，换来源须明确 replace=true。")
        return _item(control, doc, args)
    if ("id" in args) == ("inventory_id" in args):
        if name == "map_select" and doc["type"] == "model@1":
            raise InvalidArguments("单行用 id，多行用 ids。只传已登记的映射行编号。")
        raise InvalidArguments(
            "请给出已有映射行 id，或复用输入时单独给出 inventory_id。"
        )
    field = "id" if "id" in args else "inventory_id"
    if name == "map_candidates":
        if set(args) == {field, "receipt", "reason"}:
            args = {
                field: args[field],
                "alternatives": [dict(receipt=args["receipt"], reason=args["reason"])],
            }
        elif set(args) != {field, "alternatives"}:
            raise InvalidArguments(
                "单条候选传 receipt 和 reason，多条只传 alternatives。"
            )
    found = [r for r in rows if r.get(field) == args[field]]
    if not found:
        result = {
            "ok": False,
            "code": "mapping_row_missing",
            "error": "未找到映射行，请核对行 ID。",
        }
        if doc["type"] == "model@1" and "read" in control.tools and rows:
            result["tips"] = "已有行 id 如 " + "、".join(r["id"][:40] for r in rows[:3])
        return result
    row = found[0]
    if len(found) != 1 or sum(r.get("id") == row.get("id") for r in rows) != 1:
        raise ValueError("行编号重复，请先核对主稿。")
    if field == "inventory_id":
        args = {k: v for k, v in args.items() if k != field}
        args["id"] = row["id"]
    if name in ("map_candidates", "map_defer"):
        return _item(control, doc, args)
    if name != "map_select":
        raise ValueError("未知映射操作。")
    if row.get("quantity") is None:
        raise ValueError("目标量未知。")
    if row.get("selected") and not args.get("replace"):
        raise ValueError("改选须明确 replace=true。")
    choice, unit = _selection(control, doc, args, row["unit"])
    # An explicitly unresolved selection can be retained without computing an
    # incompatible conversion or requesting access to an unnecessary tool.
    if (
        choice["boundary"] != "clear"
        or choice["fulfillment"] in ("unknown", "missing")
        or choice.get("transport_review") == "unresolved"
    ):
        choice["hold"] = True
    auto = None
    if (
        unit != row["unit"]
        and "conversion_id" not in args
        and choice.get("basis_quote")
        and not choice.get("hold")
    ):
        # Pure changes of unit only. Never infer concentration, density or transport.
        if "calculation.convert" not in control.spec["agents"][control.actor].get(
            "tools", []
        ):
            return control.denied()
        from harness.tools.calculation.main import convert_record

        root = calculations.directory(control.project, control.spec["run_id"])
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        units = dict(quantity=row["quantity"], from_unit=row["unit"], to_unit=unit)
        if row.get("inventory_id"):
            units["item_id"] = row["inventory_id"]
        else:
            trace = next(
                (
                    t
                    for t in row["trace"]
                    if "quantity" in t["fields"]
                    and t["origin"] in ("source", "derived")
                ),
                None,
            )
            if trace and trace.get("calculation_id"):
                # Preserve the exact fraction as well as the link to the adopted
                # amount. The row validation below still checks the original unit.
                units = dict(calculation_id=trace["calculation_id"], to_unit=unit)
            elif trace:
                units["ref"] = trace["ref"]
        try:
            auto = convert_record(root, units)["calculation_id"]
        except ValueError as exc:
            raise ValueError(f"id={row['id']} ({row['unit']} → {unit}) {exc}") from exc
        choice["conversion_id"] = auto
    result = _item(control, doc, choice)
    if auto:
        result["auto_conversion"] = auto
    return result


def write(control, name, args):
    """Use the ordinary last-read revision and atomic writer lock, including for a summary."""
    spec = control.spec
    implicit = control.revision is None
    role = spec["agents"][control.actor]
    compact = (
        name != "map_item"
        if role.get("controls") is not None
        else role.get("mapping_tools") in {"compact", "candidates"}
    )
    if (implicit and not compact) or (
        args.get("replace") and (implicit or control.implicit_read)
    ):
        raise ValueError("替换已有内容或使用传统接口前，请先用 read() 核对当前稿。")
    current = control.project.read(spec["key"])
    revision = current["revision"] if implicit else control.revision
    if current["revision"] != revision:
        raise ValueError("稿件已变更，请用 read() 核对后再修改。")
    doc = current["data"]
    if doc["type"] not in ("mapping@4", "model@1"):
        raise ValueError("只可操作 mapping@4 或 model@1 工作稿。")
    result: dict
    if name == "map_summary":
        if (implicit or control.implicit_read) and (
            any(
                k in args and doc.get(k) for k in ("evidence", "gaps", "reference_flow")
            )
            or (
                "database_status" in args
                and doc["context"].get("database_status")
                not in (None, "unknown", args["database_status"])
            )
        ):
            raise ValueError("覆盖已有汇总、证据或基准前，请用 read() 核对。")
        result = _summary(control, doc, args)
    elif name == "map_item":
        result = _item(control, doc, args)
    elif name == "map_select" and "ids" in args:
        result = _select_rows(control, doc, args)
        if result.get("ok") is False:
            return result
    else:
        result = _compact(control, doc, name, args)
        if result.get("ok") is False:
            return result
    model = doc["type"] == "model@1"
    refresh = (
        model
        and "map_summary" in control.tools
        and name in ("map_record", "map_select", "map_defer")
        and "auto_gaps" in spec["schema"]["properties"]
    )
    if refresh:
        summary = _summary(control, doc, {}, refresh=True)
        result.update(coverage=summary["coverage"], ready=summary["ready"])
    updated = control.project.edit(
        spec["key"],
        spec["owner"],
        revision,
        [dict(op="replace", path="", value=doc)],
        control.actor,
        skip_unchanged=model or name == "map_candidates",
        refresh_gaps=refresh or (model and name == "map_summary"),
    )
    if implicit:
        control.implicit_read = True
        result["auto_read"] = True
    control.revision = updated["revision"]
    return dict(ok=True, revision=control.revision, **result)
