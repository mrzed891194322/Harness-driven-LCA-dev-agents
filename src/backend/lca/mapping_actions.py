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
_SCOPE_FIELDS = (
    "process_description",
    "reference_description",
    "technology_description",
)
_BASIS_FIELDS = ("flow_name", "flow_description", *_SCOPE_FIELDS)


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


def descriptors(aliases, schema, mode="legacy", *, bound=False):
    definitions = schema["$defs"]
    adoption = definitions["adoption"]["properties"]
    state = definitions["row"]["properties"]["state"]
    database = schema["properties"]["context"]["properties"]["database_status"]
    observation = dict(
        _object(
            source=_choices(*aliases) if aliases else _TEXT,
            cell={**_TEXT, "description": "工作表!单元格，自动读取原值。"},
            quote={
                **_TEXT,
                "description": "给定 line 时可省略。否则摘录唯一原句，必须包含所报读数。",
            },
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
    legacy = {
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
                    _object(name=_TEXT, observation=observation, calculation_id=_CALC),
                    required=["name"],
                    description="计划的交付基准，原件 observation 或推算 calculation_id 二选一。推算基准的原始 inputs.ref 用完整资料 ID#位置。",
                ),
                no_data={"type": "boolean"},
            ),
        ),
    }

    if mode == "legacy":
        return legacy
    # Do not expose the composite row editor on compact or proposal-only roles.
    props = legacy["map_item"][1]["properties"]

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
                "description": "复用输入可改传唯一的原清单行 ID。与 id 二选一。",
            }
        else:
            form["required"].append("id")
        return form

    tools: dict[str, tuple[str, dict]] = {
        "map_candidates": (
            "给已有映射行补候选。单个给 receipt 和 reason，多个给 alternatives=[{receipt,reason}]。"
            "只补候选，不决定采用。尚未建行可直接 send 回执编号和依据。",
            existing("alternatives", "reason", receipt=_PROVIDER, required=[]),
        )
    }
    if mode == "candidates":
        return tools
    source_fields = (
        ["inventory_id"] if bound else ["flow", "observations", "calculation_id"]
    )
    tools["map_record"] = (
        "给出 inventory_id 和 reason，自动带入用量和来源。省略 id 时沿用清单行 ID。"
        if bound
        else "记录原件用量。observations 每项给 source 和 cell 或原文 line/quote。文本读数另给 value，数量要有 unit。目标未知时只记带 field 的观察；推算主量传 calculation_id。",
        fields(
            "id",
            "reason",
            *source_fields,
            "replace",
            state=_choices("pending", "excluded"),
            required=["inventory_id", "reason"]
            if bound
            else ["id", "reason", "flow", "observations"],
        ),
    )
    tools["map_defer"] = (
        "给已有行标记暂缓、排除或检索后未匹配，保留观察量和备选。撤销已有选择需 replace=true。",
        existing(
            "reason",
            "replace",
            state=_choices("pending", "excluded", "unmatched"),
            required=["reason"],
        ),
    )
    tools["map_select"] = (
        "给已有行选择供方。reason 说明口径与边界。计量依据摘录 basis_quote 或指明回执字段 basis_field。"
        "仅 included 传 scope_quote 或 scope_field，仅 separate 传 covered_by。运输有疑问传 transport_review。"
        "同一物理量自动折算兼容单位，不同计量口径须给 conversion_id。推算主量的折算可在 inputs 引用主量 calculation_id。未核清可 hold，改选用 replace。",
        existing(
            "reason",
            "basis_quote",
            "fulfillment",
            "scope_quote",
            "covered_by",
            "boundary",
            "transport_review",
            "related_ids",
            "conversion_id",
            "hold",
            "replace",
            receipt=_PROVIDER,
            basis_field=_choices(*_BASIS_FIELDS),
            scope_field=_choices(*_SCOPE_FIELDS),
            state=_choices("matched", "proxy"),
            required=["receipt", "state", "reason", "boundary", "fulfillment"],
        ),
    )
    summary, form = legacy["map_summary"]
    if bound:
        del form["properties"]["reference_flow"]
    tools["map_summary"] = (
        summary
        + " 省略 gaps 时按未决行的理由补充缺口。无数据可仅传 no_data=true、evidence=['S1#范围及结果'] 和 gaps，不要求交付基准。"
        "省略库状态且当前未知时，仅凭本轮核验通过的 ready 行回执标记查询可用。库身份另核。",
        form,
    )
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
    rows = doc["data"]["items"]
    compact = control.spec["agents"][control.actor].get("mapping_tools") == "compact"
    if compact and "gaps" not in args:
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
        context["database_status"] = args["database_status"]
    elif inferred:
        # Provisional only: validate() below reopens all selected receipts under
        # this run before this copy can be saved. This does not identify the DB.
        context["database_status"] = "available"
    for k in ("gaps", "evidence"):
        if k in args:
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
        doc["reference_flow"] = dict(
            name=basis["name"], ref=ref, quantity=value, unit=unit
        )
    if args.get("no_data"):
        if rows or not doc.get("evidence") or not doc["gaps"]:
            raise ValueError(
                "no_data 仅用于空明细，须传 evidence=['完整资料ID#查证范围及结果'] 和 gaps=['缺口']。无需编造交付基准。"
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
    problems = control.validate(doc)
    if problems:
        # Return independent problems together, so a writer need not retry
        # the whole summary once per row to discover the next error.
        details = []
        for p in problems[:5]:
            path = p["path"]
            index = path.removeprefix("/data/items/").partition("/")[0]
            if (
                path.startswith("/data/items/")
                and index.isdigit()
                and int(index) < len(rows)
            ):
                path += f" (id={rows[int(index)].get('id', '?')})"
            details.append(f"{path} {p['message']}")
        raise ValueError("；".join(details))
    result: dict = dict(coverage=doc["coverage"], rows=len(rows), ready=ready)
    if compact:
        result["database_status"] = context.get("database_status", "unknown")
        if inferred:
            result["database_status_source"] = "selected_receipts"
            result["database_notice"] = (
                "本轮所选回执证明查询服务可用。库名、版本与系统模型仍须另核。"
            )
    return result


def _row_hint(rows):
    """Bound the index preview; never guess by item number or similarity."""
    options = []
    for row in rows[:12]:
        key = row.get("id")
        if isinstance(key, str) and len(key) <= 100:
            options.append(dict(id=key, flow=str(row.get("flow", ""))[:60]))
    return {
        "ok": False,
        "code": "mapping_row_missing",
        "error": (
            "没有这个映射行 ID。请按返回的行 ID 核对，完整列表用 read(index=true)。"
            if rows
            else "当前稿尚未建行。"
        )
        + "没有对应行可用 send 传回供方回执编号和依据，无需反复猜行号。",
        "item_count": len(rows),
        "choices": options,
    }


def _receipt_quotes(choice, provider):
    """Only quote the specific field the author explicitly identified."""
    for prefix in ("basis", "scope"):
        cited = choice.pop(prefix + "_field", None)
        field = prefix + "_quote"
        if not cited:
            continue
        if field in choice:
            raise ValueError(f"{field} 和 {prefix}_field 只能二选一。")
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
        raise ValueError(
            "仅 fulfillment=included 时必须传 scope_field 或 scope_quote。未证实则选 unknown 并暂缓。"
        )
    if (choice["fulfillment"] == "separate") != ("covered_by" in choice):
        raise ValueError(
            "仅 fulfillment=separate 时必须用 covered_by 指定负责补足服务的映射行 ID。"
        )


def _compact(control, doc, name, args):
    """Translate one explicit intent. Never manufacture a decision from an offer."""
    rows = doc["data"]["items"]
    if name == "map_record":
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
            raise ValueError(
                "该编号已存在。只补备选用 map_candidates，换来源须明确 replace=true。"
            )
        return _item(control, doc, args)
    if ("id" in args) == ("inventory_id" in args):
        raise ValueError("请给出已有映射行 id，或复用输入时单独给出 inventory_id。")
    field = "id" if "id" in args else "inventory_id"
    found = [r for r in rows if r.get(field) == args[field]]
    if not found:
        return _row_hint(rows)
    row = found[0]
    if len(found) != 1 or sum(r.get("id") == row.get("id") for r in rows) != 1:
        raise ValueError("行编号重复，请先核对主稿。")
    if field == "inventory_id":
        args = {k: v for k, v in args.items() if k != field}
        args["id"] = row["id"]
    if name == "map_candidates":
        # AdditionalProperties is false. No caller-supplied draft, state, actor or patch.
        if set(args) == {"id", "receipt", "reason"}:
            args = dict(
                id=args["id"],
                alternatives=[dict(receipt=args["receipt"], reason=args["reason"])],
            )
        if set(args) != {"id", "alternatives"}:
            raise ValueError(
                "补候选给出行 ID 后，单条传 receipt 和 reason，多条只传 alternatives。"
            )
        return _item(control, doc, args)
    if name == "map_defer":
        return _item(control, doc, args)
    if name != "map_select":
        raise ValueError("未知映射操作。")
    if row.get("quantity") is None:
        raise ValueError("目标量未知。可用 map_candidates 保留供方，待补证后选择。")
    if row.get("selected") and not args.get("replace"):
        raise ValueError("改选须明确 replace=true。")
    choice = {**args, "boundary_reason": args["reason"]}
    key = choice["provider_receipt_id"] = choice.pop("receipt")
    try:
        provider = mapping_receipts.read_provider(
            mapping_receipts.directory(control.project, control.spec["run_id"]), key
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError("请使用本次运行的供方回执编号。") from exc
    _receipt_quotes(choice, provider)
    unit = provider["unit"]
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
        from . import access

        grant = access.check(control.spec, control.actor, "calculation.convert")
        if not grant["allowed"]:
            return {"ok": False, **grant}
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
                    if "quantity" in t["fields"] and t["origin"] == "source"
                ),
                None,
            )
            if trace:
                units["ref"] = trace["ref"]
        try:
            auto = convert_record(root, units)["calculation_id"]
        except ValueError as exc:
            raise ValueError(
                f"{exc} 原量 {row['quantity']} {row['unit']}，供方单位 {unit}。"
                "口径或量纲不同须用具名 inputs 保留原量和原单位，给出 conversion_id，或先 hold=true。"
            ) from exc
        choice["conversion_id"] = auto
    result = _item(control, doc, choice)
    if auto:
        result["auto_conversion"] = auto
    return result


def write(control, name, args):
    """Use the ordinary last-read revision and atomic writer lock, including for a summary."""
    spec = control.spec
    implicit = control.revision is None
    compact = spec["agents"][control.actor].get("mapping_tools") in {
        "compact",
        "candidates",
    }
    if (implicit and not compact) or (
        args.get("replace") and (implicit or control.implicit_read)
    ):
        raise ValueError("替换已有内容或使用传统接口前，请先用 read() 核对当前稿。")
    current = control.project.read(spec["key"])
    revision = current["revision"] if implicit else control.revision
    if current["revision"] != revision:
        raise ValueError("稿件已变更，请用 read() 核对后再修改。")
    doc = current["data"]
    if doc["type"] != "mapping@4":
        raise ValueError("只可操作 mapping@4 工作稿。")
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
    else:
        result = _compact(control, doc, name, args)
        if result.get("ok") is False:
            return result
    updated = control.project.edit(
        spec["key"],
        spec["owner"],
        revision,
        [dict(op="replace", path="", value=doc)],
        control.actor,
    )
    if implicit:
        control.implicit_read = True
        result["auto_read"] = True
        result["notice"] = "已自动获取当前稿。覆盖、复核或正式交卷前用 read() 核对。"
    control.revision = updated["revision"]
    return dict(ok=True, revision=control.revision, **result)
