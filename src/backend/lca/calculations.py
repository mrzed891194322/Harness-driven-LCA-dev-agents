"""Bind explicitly adopted foreground results to this run's calculation receipts."""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from .storage import Project, load_json, safe_id

_ID = re.compile(r"calc_[0-9a-f]{24}")


def directory(project: Project, run: str) -> Path:
    return project._file(f"runs/{safe_id(run)}/calculations")


def read_record(folder: Path, key: str) -> dict:
    path = folder / f"{key}.json"
    if not _ID.fullmatch(key) or path.is_symlink():
        raise ValueError("计算回执编号无效")
    record = load_json(path)
    if record["calculation_id"] != key or record["ok"] is not True:
        raise ValueError("计算回执不匹配")
    return record


def collect(folder: Path, data: dict, records: dict) -> list[dict]:
    """Check a schema-valid document. Follow receipt links, never evaluate formula text."""
    errors = []

    def error(path, message):
        if len(errors) < 40:
            errors.append({"path": path, "code": "calculation", "message": message})

    def lookup(key, path):
        if key not in records:
            try:
                records[key] = read_record(folder, key)
            except (OSError, ValueError, KeyError, TypeError):
                error(
                    path + "/calculation_id",
                    "本次工作区无对应计算回执，请核对编号或重新计算。",
                )
                return None
        return records[key]

    for i, row in enumerate(data["data"]["items"]):
        for j, trace in enumerate(row["trace"]):
            path = f"/data/items/{i}/trace/{j}"
            if key := trace.get("calculation_id"):
                record = lookup(key, path)
                if record:
                    for field in ("formula", "inputs", "quantity", "unit"):
                        actual = trace if field in ("formula", "inputs") else row
                        if actual[field] != record[field]:
                            pointer = path if actual is trace else f"/data/items/{i}"
                            error(
                                pointer + "/" + field,
                                f"{field} 与采用的计算回执不一致，请照录返回值。",
                            )
            for k, item in enumerate(trace.get("inputs", [])):
                if key := item.get("calculation_id"):
                    location = f"{path}/inputs/{k}"
                    source = lookup(key, location)
                    if source:
                        value = Fraction(source["exact"])
                        amount = int(value) if value.denominator == 1 else float(value)
                        if item["quantity"] != amount or item["unit"] != source["unit"]:
                            error(location, "请采用上一步的未舍入输入值及单位。")

    # Intermediate steps need not have their own inventory rows.
    pending = list(records.values())
    while pending:
        for item in pending.pop()["inputs"]:
            if (key := item.get("calculation_id")) and key not in records:
                if record := lookup(key, "/data/items"):
                    pending.append(record)
    return errors
