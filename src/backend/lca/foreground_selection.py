"""One active quantity per inventory row, with immutable source readings."""

from .cell_evidence import literal_key


def user_choices(metadata):
    """Explicit choices on the current plan supersede inherited ones."""
    return {
        **metadata.get("inherited_selections", {}),
        **metadata.get("requested_selections", {}),
    }


def _readings(row):
    source = next(
        (
            t
            for t in row["trace"]
            if t["origin"] == "source" and t["fields"] == ["quantity"]
        ),
        None,
    )
    if not source or row["state"] != "known" and "selection" not in row:
        raise ValueError("仅能为直接摘录的数量追加同基准读数。")
    if "selection" in row:
        return {t["evidence_id"]: t for t in row["trace"] if "evidence_id" in t}
    # Promote an existing single reading, including pre-selection corrections.
    source["evidence_id"] = "E1"
    readings = {"E1": source}
    if correction := source.get("correction"):
        previous = next(
            (
                t
                for t in row["trace"]
                if t["origin"] == "source" and t["fields"] == ["correction_value"]
            ),
            None,
        )
        if not previous or previous["raw"]["value"] != correction["value"]:
            raise ValueError("原更正缺少独立出处，请先核对原稿。")
        previous.update(evidence_id="E2", reason=correction["reason"])
        correction["evidence_id"] = "E2"
        readings["E2"] = previous
    return readings


def choose(row, args, new, metadata):
    """Update a detached draft row. Only the host can attribute a user choice."""
    readings = _readings(row)
    source = readings["E1"]
    previous = row.get("selection")
    selected = (
        "E2" if source.get("correction", {}).get("decision") == "adopted" else "E1"
    )
    if previous:
        selected = previous["selected"]
    reason = args["reason"]
    if new:
        for key, old in readings.items():
            if (
                literal_key(new["ref"]) == literal_key(old["ref"])
                and new["raw"] == old["raw"]
            ):
                raise ValueError(f"原件读数已登记，改选请传 selected={key}。")
        key = f"E{len(readings) + 1}"
        decision = args["decision"]
        new.update(fields=[f"quantity_{key}"], evidence_id=key, reason=reason)
        readings[key] = new
        row["trace"].append(new)
        if decision in ("proposed", "adopted", "rejected"):
            source["correction"] = dict(
                evidence_id=key,
                value=args["value"],
                actor=new["actor"],
                reason=reason,
                decision=decision,
            )
        if decision in ("select", "adopted"):
            selected = key
        elif decision == "pending":
            selected = None
        elif previous:
            reason = previous["reason"]
    else:
        if not previous:
            raise ValueError("本行只有一个读数，请先用 ref、value、decision 追加候选。")
        selected = args["selected"]
        if selected is not None and selected not in readings:
            raise ValueError("selected 请传本行已有编号 " + "、".join(readings) + "。")

    requested = user_choices(metadata).get(row["id"])
    if requested and requested != selected:
        raise ValueError(f"本行用户指定了 {requested}，请传 selected={requested}。")
    row["selection"] = dict(
        selected=selected, by="user" if requested else "agent", reason=reason
    )
    if selected is None:
        row.update(quantity=None, state="unknown", reason=reason)
    else:
        row.update(quantity=readings[selected]["raw"]["value"], state="known")
        if previous and previous["selected"] is None:
            row.pop("reason", None)
    change = source.get("correction")
    if change:
        if change["evidence_id"] == selected:
            change["decision"] = "adopted"
        elif change["decision"] == "adopted":
            # A later choice supersedes adoption. Keep the evidence and reason.
            change["decision"] = "proposed"


def check(row, path, error, *, coverage, requested, inherited, final):
    selection = row.get("selection")
    traces = [t for t in row["trace"] if "evidence_id" in t]
    where = path + "/selection"
    if inherited:
        # A generic remove-and-reinsert operation must not silently rebind an ID.
        current = {t["evidence_id"]: {"ref": t["ref"], "raw": t["raw"]} for t in traces}
        if any(current.get(key) != record for key, record in inherited.items()):
            error(where, "selection", "请保留父版的候选编号、原值、单位和出处。")
    if (
        final
        and requested
        and (
            not selection
            or selection["selected"] != requested
            or selection["by"] != "user"
        )
    ):
        error(
            where, "selection", f"用户指定 {requested}，请用 correct_item 选用该编号。"
        )
    if not selection:
        if traces or any(
            "evidence_id" in t.get("correction", {}) for t in row["trace"]
        ):
            error(where, "selection", "候选读数须保留 selection。")
        return
    chosen = selection["selected"]
    if final and selection["by"] == "user" and (not requested or requested != chosen):
        error(where, "selection", "只有用户明确指定的证据编号可记为 user。")
    readings = {t["evidence_id"]: t for t in traces}
    if len(traces) < 2 or set(readings) != {f"E{i + 1}" for i in range(len(traces))}:
        error(where, "selection", "同一行至少两个候选，编号从 E1 起且不能重复。")
        return
    seen = set()
    for key, trace in readings.items():
        raw = trace["raw"]
        if type(raw["value"]) not in (int, float) or raw.get("unit") != row["unit"]:
            error(where, "selection", "候选须为相同基准、相同单位的原件数值。")
            return
        field = trace["fields"][0]
        expected = "quantity" if key == "E1" else "quantity_" + key
        if field != expected and not (key == "E2" and field == "correction_value"):
            error(where, "selection", "候选编号须与登记字段一致。")
        record = literal_key(trace["ref"]), raw["value"]
        if record in seen:
            error(where, "duplicate", "同一出处的同一读数不能重复登记。")
        seen.add(record)
        if key != "E1" and "correction" in trace:
            error(where, "selection", "更正另列原始读数，候选只采用 raw。")
    if any("quantity" in t["fields"] and t is not readings["E1"] for t in row["trace"]):
        error(where, "selection", "候选之外不得再登记另一条 quantity 依据。")
    if chosen is None:
        if row["state"] != "unknown" or (final and coverage != "partial"):
            error(
                where,
                "selection",
                "待定行须留空数量，并用 set_summary 登记 partial 和缺口。",
            )
    elif (
        chosen not in readings
        or row["state"] != "known"
        or row["quantity"] != readings[chosen]["raw"]["value"]
    ):
        error(where, "selection", "quantity 必须等于本行唯一选中读数。")
    change = readings["E1"].get("correction")
    if change:
        key = change.get("evidence_id")
        if (
            key not in readings
            or key == "E1"
            or change["value"] != readings[key]["raw"]["value"]
        ):
            error(where, "selection", "更正须指向有独立出处的候选读数。")
        if (change["decision"] == "adopted") != (key == chosen):
            error(where, "selection", "更正采用值与所选读数不一致。")
