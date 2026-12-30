"""Host-scoped, immutable openLCA evidence. The model never supplies a path."""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Literal

Section = Literal["inventory", "impacts", "contributions", "scenarios"]
SECTIONS = ("inventory", "impacts", "contributions", "scenarios")


def directory() -> Path:
    folder = Path(os.environ.get("HARNESS_SYSTEM_DIR", ""))
    if not folder.is_absolute() or not folder.is_dir() or folder.resolve() != folder:
        raise ValueError("本轮未配置有效的系统计算回执目录。")
    return folder


def save(folder: Path, record: dict) -> dict:
    """Publish the complete result before issuing its ID. Return a short preview."""
    key = "system_" + secrets.token_hex(12)
    record = {"ok": True, "system_receipt_id": key, **record}
    numeric = [s for s in SECTIONS if s in record]
    record["counts"] = {s: len(record[s]) for s in numeric}
    try:
        tmp = tempfile.NamedTemporaryFile(
            dir=folder, delete=False, mode="w", encoding="utf8"
        )
        try:
            with tmp:
                json.dump(record, tmp, ensure_ascii=False, allow_nan=False)
            os.link(tmp.name, folder / (key + ".json"))
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except OSError:
        raise ValueError("无法保存系统计算回执。") from None
    # A product system can have many baseline parameter overrides. Keep the
    # complete calculation setups only in the sealed record.
    brief = {k: v for k, v in record.items() if k not in numeric and k != "runs"}
    for section in numeric:
        brief[section] = record[section][:3]
    brief["truncated"] = any(n > 3 for n in record["counts"].values())
    return brief


def read_record(folder: Path, system_receipt_id: str) -> dict:
    if (
        not isinstance(system_receipt_id, str)
        or not re.fullmatch(r"system_[0-9a-f]{24}", system_receipt_id)
        or folder.resolve() != folder
        or not folder.is_dir()
    ):
        raise ValueError("回执目录或编号无效。")
    path = folder / (system_receipt_id + ".json")
    if path.is_symlink() or not path.is_file():
        raise ValueError("本轮无该系统计算回执。")
    try:
        with path.open(encoding="utf8") as stream:
            result = json.load(stream)
    except (OSError, ValueError):
        raise ValueError("系统回执无法读取。") from None
    if (
        not isinstance(result, dict)
        or result.get("system_receipt_id") != system_receipt_id
        or result.get("ok") is not True
        or result.get("operation") not in ("solve_system", "create_system")
    ):
        raise ValueError("系统回执不匹配。")
    return result


def read_system_result(
    system_receipt_id: str,
    section: Section,
    offset: int = 0,
    limit: int = 20,
    search: str = "",
) -> dict:
    if (
        not re.fullmatch(r"system_[0-9a-f]{24}", system_receipt_id)
        or section not in SECTIONS
    ):
        raise ValueError("回执编号或分区无效。")
    if (
        type(offset) is not int
        or offset < 0
        or type(limit) is not int
        or not 1 <= limit <= 50
    ):
        raise ValueError("offset 应非负，limit 应在 1 到 50 之间。")
    result = read_record(directory(), system_receipt_id)
    if result["operation"] != "solve_system" or not isinstance(
        result.get(section), list
    ):
        raise ValueError("回执或分区不匹配。")
    contents = result[section]
    indices = range(len(contents))
    if search.strip():
        query = search.strip().casefold()
        indices = [
            i
            for i, r in enumerate(contents)
            if any(
                query in str(r.get(field) or "").casefold()
                for field in (
                    "name",
                    "flow_id",
                    "impact_id",
                    "process_id",
                    "target_id",
                    "compartment",
                )
            )
        ]
    end = min(len(indices), offset + limit)
    rows = [contents[i] for i in indices[offset:end]]
    # Keep even very long process names within a practical MCP response budget.
    while (
        end > offset + 1 and len(json.dumps(rows, ensure_ascii=False).encode()) > 14500
    ):
        end -= 1
        rows.pop()
    return {
        "ok": True,
        "system_receipt_id": system_receipt_id,
        "section": section,
        "offset": offset,
        "total": len(indices),
        "next_offset": end if end < len(indices) else None,
        "indices": list(indices[offset:end]),
        "items": rows,
    }
