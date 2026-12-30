"""Bound model-visible JSON by encoded UTF-8 bytes, not character count."""

from __future__ import annotations

import json

from .contracts import id_field, indexed_rows

# Below the Pi MCP middle-truncation threshold, including the JSON envelope.
BUDGET = 16 * 1024


def encode(data) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def fits(result: dict) -> bool:
    return len(encode(result).encode()) <= BUDGET


def page(text: str, offset: int, limit: int, **extra) -> dict:
    """Unicode offsets refer to the original string, even across JSON escapes."""
    total = len(text)
    text = text[offset : offset + limit]
    if not 0 <= offset <= total:
        raise ValueError("offset 超出内容范围")

    def chunk(size: int) -> dict:
        end = offset + size
        return {
            **extra,
            "text": text[:size],
            "offset": offset,
            "total": total,
            "next_offset": end if end < total else None,
            "has_more": end < total,
        }

    high = min(len(text), limit, BUDGET)
    result = chunk(high)
    if fits(result):
        return result
    low = 0
    while low < high:
        mid = (low + high + 1) // 2
        if fits(chunk(mid)):
            low = mid
        else:
            high = mid - 1
    if not low:
        raise ValueError("元数据过长，请精简名称或备注。")
    return chunk(low)


def document(data, args: dict, *, field: str = "data", schema=None, **extra) -> dict:
    """Small documents stay structured. Large ones expose an index and resumable JSON."""
    info = {"ok": True, **extra}
    name = id_field(schema)
    items = indexed_rows(data, schema)
    if args.get("item_ids") or args.get("index"):
        legacy = data.get("data") if isinstance(data, dict) else None
        legacy_list = isinstance(legacy, dict) and isinstance(legacy.get("items"), list)
        if not (schema or {}).get("x-lca-index") and not legacy_list:
            raise ValueError("当前文档没有可索引的条目数组。")
        valid = [
            x for x in items if isinstance(x, dict) and isinstance(x.get(name), str)
        ]
        if args.get("index"):
            if args.get("item_ids"):
                raise ValueError("index 与 item_ids 请分开使用。")
            data = [x[name] for x in valid]
            field = "item_ids"
            info.update(item_count=len(items))
        else:
            selected = [x for x in valid if x[name] in args["item_ids"]]
            if len(selected) != len(args["item_ids"]) or len(
                {x[name] for x in selected}
            ) != len(selected):
                raise ValueError("条目 ID 不存在或重复，请先用 index=true 核对。")
            data = selected
            field = "items"
    full = {**info, field: data}
    if "offset" not in args and "limit" not in args and fits(full):
        return full
    if field == "data" and items:
        info["item_count"] = len(items)
        info["index_hint"] = "index=true 查看行 ID，item_ids=[...] 查看指定条目。"
        if not args.get("offset"):
            ids = [x.get(name) for x in items if isinstance(x, dict)]
            if len(encode(ids).encode()) <= 2048:
                info["item_ids"] = ids
    return page(
        encode(data),
        args.get("offset", 0),
        args.get("limit", 16000),
        **info,
        field=field,
        encoding="json",
    )
