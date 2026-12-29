"""Resolve optional handoff references without granting access or changing a draft."""

from __future__ import annotations

from . import calculations, mapping_receipts, shared_notes
from .pages import encode, fits


def prepare(control, args: dict) -> dict:
    spec = control.spec
    project, actor, target = control.project, control.actor, args["to"]
    partners = spec["agents"]
    can_read = "read" in partners[target].get("shared_notes", [])
    mine = partners[actor].get("shared_notes", [])
    attachments = []
    result = dict(args)
    if ids := args.get("item_ids"):
        data = project.read(spec["key"])["data"]
        table = data.get("data") if isinstance(data, dict) else None
        rows = table.get("items") if isinstance(table, dict) else None
        if not isinstance(rows, list):
            raise ValueError("本稿没有可引用的条目列表，请传文字或共享记录。")
        keys = [r.get("id") for r in rows if isinstance(r, dict)]
        if any(keys.count(key) != 1 for key in ids):
            raise ValueError(
                "引用行不存在或不唯一。用 read(index=true) 查看已有行，未建行时只传回执或文字。"
            )
        attachments.append("主稿行 item_ids=" + encode(ids))
    if ids := args.get("receipt_ids"):
        for rid in ids:
            try:
                if rid.startswith("provider_"):
                    mapping_receipts.read_provider(
                        mapping_receipts.directory(project, spec["run_id"]), rid
                    )
                else:
                    calculations.read_record(
                        calculations.directory(project, spec["run_id"]), rid
                    )
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise ValueError("引用的本轮回执不可用，请核对编号。") from exc
        attachments.append("本轮回执 " + ", ".join(ids))
    if ids := args.get("note_ids"):
        if not can_read or "read" not in mine:
            raise ValueError(
                "双方均须获准读取共享记录，才能引用。可改发短消息与已核实的回执编号。"
            )
        for note in ids:
            shared_notes.read(project, spec, note_id=note, limit=1)
        attachments.append(
            "共享记录，用 shared_read(note_id=编号) 核对全文：" + ", ".join(ids)
        )
    suffix = "".join("\n" + s for s in attachments)
    result["message"] += suffix

    def small(obj):
        return fits(dict(ok=True, accepted=True, actor=actor, tool="send", **obj))

    if not small({**result, "message": suffix + "x" * 1800}):
        raise ValueError("交接引用过多，请缩短或减少所附编号。")
    if len(args["message"]) > 4000 or not small(result):
        if not (can_read and "write" in mine):
            raise ValueError("消息过长且无共享权限，请仅传结论、行号或回执编号。")
        result.update(shared_notes.handoff(project, spec, actor, args["message"]))
        result["message"] += suffix
    return result
