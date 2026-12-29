"""Build mapping rows from bound inputs and receipts. Never choose a provider or infer scope."""

from __future__ import annotations

from copy import deepcopy

from . import calculations, mapping_receipts


def _object(**fields):
    return dict(type="object", properties=fields, additionalProperties=False)


def _choices(*values):
    return {"type": "string", "enum": list(values)}


_TEXT = {"type": "string", "pattern": r"\S"}
_LINE = {"type": "integer", "minimum": 1}
_CALC = {"type": "string", "pattern": "^calc_[0-9a-f]{24}$"}
_PROVIDER = {"type": "string", "pattern": "^provider_[0-9a-f]{24}$"}


def descriptors(aliases, schema):
    definitions = schema["$defs"]
    adoption = definitions["adoption"]["properties"]
    state = definitions["row"]["properties"]["state"]
    database = schema["properties"]["context"]["properties"]["database_status"]
    observation = dict(
        _object(
            source=_choices(*aliases) if aliases else _TEXT,
            cell={**_TEXT, "description": "工作表!单元格，自动读取原值。"},
            quote={**_TEXT, "description": "纯文本唯一原句，重句加 line。"},
            line=_LINE,
            end_line=_LINE,
            value={"type": "number", "description": "文本中实际读数。"},
            unit=_TEXT,
            field={
                **_TEXT,
                "description": "直接用量为 quantity。其他观察用有意义的字段名。",
            },
        ),
        required=["source"],
    )
    return {
        "map_item": (
            "read() 后按 id 建一行。绑定清单传 inventory_id，直读传 flow 和 observations。"
            "主量推算传 calculation_id，供方折算另传 conversion_id。"
            "已有行只传 id 和 alternatives 可补候选。选用时传 state、provider_receipt_id、basis_quote、"
            "boundary、fulfillment、boundary_reason、reason。工具绑定候选、回执、公式、单位和出处。"
            "不确定时用 pending 或 hold=true；更换已选项须 replace=true。写稿不交卷。",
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
            "写入整稿的缺口及查库状态，可填写交付基准与查证说明。"
            "自动区分 partial、complete。无明细时必须明确 no_data 并给出 evidence 与 gaps。"
            "不会自动交卷或清除已有缺口。给出 gaps 时将替换旧列表，确认解决后传空数组。",
            _object(
                database_status=_choices(*database["enum"]),
                gaps={"type": "array", "items": _TEXT},
                evidence={"type": "array", "minItems": 1, "items": _TEXT},
                reference_flow=dict(
                    _object(name=_TEXT, observation=observation),
                    required=["name", "observation"],
                ),
                no_data={"type": "boolean"},
            ),
        ),
    }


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
            raise ValueError("明确单元格自动取原值，不要再填行号、文本或数值。")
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
        raise ValueError(
            "直接用量须为带单位的数值。未知量只记已观察事实，field 请填对应名称。"
        )
    return dict(origin="source", actor=control.actor, ref=ref, fields=[field], raw=raw)


def _calc(control, key):
    try:
        rec = calculations.read_record(
            calculations.directory(control.project, control.spec["run_id"]), key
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
            raise ValueError(
                "原件行需 flow 和 observations。复杂资料可按 Schema 用 edit。"
            )
        row["flow"] = args["flow"]
    calc = args.get("calculation_id")
    direct = False
    for i, obs in enumerate(args.get("observations", [])):
        default = "observation" if inv or calc or i else "quantity"
        trace = _observation(control, obs, default)
        if "quantity" in trace["fields"]:
            if direct or inv or calc:
                raise ValueError("主量只能有一个来源。其他读数请填写各自的 field。")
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


def _item(control, doc, args):
    rows = doc["data"]["items"]
    index = next((i for i, r in enumerate(rows) if r["id"] == args["id"]), None)
    old = rows[index] if index is not None else None
    only_offers = old is not None and set(args) == {"id", "alternatives"}
    change_source = set(args).intersection(
        ("observations", "inventory_id", "calculation_id", "flow")
    )
    if (
        old
        and (change_source or ("selected" in old and not only_offers))
        and not args.get("replace")
    ):
        raise ValueError("请核对当前行。更换来源或覆盖已选供方须显式 replace=true。")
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
            _choose(control, row, args)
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
            raise ValueError(
                "选择供方请写 state=matched 或 proxy。待核项用 alternatives 保留备选。"
            )
    if row["state"] == "unmatched" and not row["candidates"]:
        raise ValueError("查无合适候选请用 edit 补全检索依据，尚未检索请保留 pending。")
    if index is None:
        rows.append(row)
    else:
        rows[index] = row
    if doc["coverage"] == "no_data":
        doc["coverage"] = "partial"
    # Check this row immediately. Scope links may point to rows the writer will add next.
    trial = dict(doc, data={"items": [row]}, coverage="partial", gaps=["draft"])
    for error in control.validate(trial, draft_row=True):
        raise ValueError(f"{error['path']} {error['message']}")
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
    }


def _summary(control, doc, args):
    if "database_status" in args:
        doc["context"]["database_status"] = args["database_status"]
    for k in ("gaps", "evidence"):
        if k in args:
            doc[k] = args[k]
    if "reference_flow" in args:
        if "inventory" in control.spec.get("inputs", {}):
            raise ValueError("标准清单的基准由宿主自动带入。")
        basis = args["reference_flow"]
        t = _observation(control, basis["observation"], "quantity")
        doc["reference_flow"] = dict(
            name=basis["name"],
            ref=t["ref"],
            quantity=t["raw"]["value"],
            unit=t["raw"]["unit"],
        )
    rows = doc["data"]["items"]
    if args.get("no_data"):
        if rows or not doc.get("evidence") or not doc["gaps"]:
            raise ValueError("no_data 仅用于空明细，须保留 evidence 和 gaps。")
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
    problems = control.validate(doc)
    if problems:
        raise ValueError(f"{problems[0]['path']} {problems[0]['message']}")
    return dict(
        coverage=doc["coverage"],
        rows=len(rows),
        ready=sum(r.get("adoption", {}).get("status") == "ready" for r in rows),
    )


def write(control, name, args):
    """Use the ordinary last-read revision and atomic writer lock, including for a summary."""
    if control.revision is None:
        raise ValueError("请先用 read() 读取当前工作稿。")
    spec = control.spec
    current = control.project.read(spec["key"])
    if current["revision"] != control.revision:
        raise ValueError("稿件已变更，请用 read() 核对后再修改。")
    doc = current["data"]
    if doc["type"] != "mapping@4":
        raise ValueError("只可操作 mapping@4 工作稿。")
    result = (
        _item(control, doc, args)
        if name == "map_item"
        else _summary(control, doc, args)
    )
    updated = control.project.edit(
        spec["key"],
        spec["owner"],
        control.revision,
        [dict(op="replace", path="", value=doc)],
        control.actor,
    )
    control.revision = updated["revision"]
    return dict(ok=True, revision=control.revision, **result)
