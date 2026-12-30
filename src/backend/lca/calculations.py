"""Bind explicitly adopted foreground results to this run's calculation receipts."""

from __future__ import annotations

import json
import re
from fractions import Fraction
from pathlib import Path

from .storage import Project, load_json, safe_id

_ID = re.compile(r"calc_[0-9a-f]{24}")


def directory(project: Project, run: str) -> Path:
    return project._file(f"runs/{safe_id(run)}/calculations")


def read_record(folder: Path, key: str, *, verify_precision: bool = False) -> dict:
    if verify_precision:
        # Adoption and arithmetic share the same current and legacy precision rules.
        # Merely viewing an older record still needs only its identity.
        from harness.tools.calculation.main import read_record as verified

        return verified(folder, key)
    path = folder / f"{key}.json"
    if not _ID.fullmatch(key) or path.is_symlink():
        raise ValueError("计算回执编号无效")
    record = load_json(path)
    if record["calculation_id"] != key or record["ok"] is not True:
        raise ValueError("计算回执不匹配")
    return record


def matches_operand(item: dict, source: dict) -> bool:
    """Links consume the exact fraction, even for older rounded receipts."""
    value = Fraction(source["exact"])
    amount = int(value) if value.denominator == 1 else float(value)
    return (
        type(item.get("quantity")) in (int, float)
        and item["quantity"] == amount
        and item.get("unit") == source["unit"]
    )


def _index(data: dict) -> tuple[dict, dict, set]:
    rows = {}
    adopted = {}
    for row in data["data"]["items"]:
        ref = row["id"]
        if ref in rows:
            raise ValueError("前景清单行编号重复。")
        rows[ref] = row
        for trace in row.get("trace", []):
            if "calculation_id" in trace:
                key = trace["calculation_id"]
                if ref in adopted or not isinstance(key, str) or not _ID.fullmatch(key):
                    raise ValueError("同一行只能采用一份有效计算回执。")
                adopted[ref] = key
    return rows, adopted, set(adopted.values())


def bind_inputs(
    folder: Path, binding: str, inputs: list[dict]
) -> tuple[list[dict], int]:
    """Resolve all cross-row operands from one host-selected working revision."""
    try:
        ctx = json.loads(binding)
        project = Project(Path(ctx["root"]), ctx["project"], workspace=True)
        if directory(project, ctx["run"]) != folder:
            raise ValueError
        with project._locked():
            data, state = project._current(ctx["key"])
            if (
                state["owner"] != ctx["owner"]
                or load_json(project._file(".run.json"))["run_id"] != ctx["run"]
                or project.receipt(ctx["owner"])
                or data["type"] not in ("foreground@4", "foreground@5")
            ):
                raise ValueError
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        raise ValueError("本轮前景主稿暂不可读取。") from None
    by_id, adopted, used = _index(data)
    resolved = []
    for item in inputs:
        ref = item.get("item_id")
        if not ref:
            if data["type"] == "foreground@5" and item.get("calculation_id") in used:
                raise ValueError("引用已被清单采用的回执时请指定 item_id。")
            resolved.append(item)
            continue
        row = by_id.get(ref)
        if (
            not row
            or row.get("state") != "known"
            or type(row.get("quantity")) not in (int, float)
            or not isinstance(row.get("unit"), str)
            or not row["unit"].strip()
        ):
            raise ValueError("item_id 须指向本稿有数量和单位的 known 行。")
        key = adopted.get(ref)
        if "calculation_id" in item and item["calculation_id"] != key:
            raise ValueError("所引计算回执与当前行不符。")
        expected = {"unit": row["unit"]}
        if key:
            try:
                record = read_record(folder, key)
            except (OSError, ValueError, KeyError, TypeError):
                raise ValueError("引用行的计算回执不可用，请核对或重算。") from None
            if (record["quantity"], record["unit"]) != (row["quantity"], row["unit"]):
                raise ValueError("引用行的数量或单位与采用回执不符。")
            expected["calculation_id"] = key  # The tool reads the exact fraction.
        else:
            expected["quantity"] = row["quantity"]
        if any(k in item and item[k] != v for k, v in expected.items()):
            raise ValueError("输入值或单位与当前行不符。")
        resolved.append({**item, **expected})
    return resolved, state["revision"]


def collect(folder: Path, data: dict, records: dict) -> list[dict]:
    """Check a schema-valid document. Follow receipt links, never evaluate formula text."""
    errors = []

    def error(path, message):
        if len(errors) < 40:
            errors.append({"path": path, "code": "calculation", "message": message})

    def lookup(key, path):
        if key not in records:
            try:
                records[key] = read_record(folder, key, verify_precision=True)
            except (OSError, ValueError, KeyError, TypeError):
                error(
                    path + "/calculation_id",
                    "本次工作区无对应计算回执，请核对编号或重新计算。",
                )
                return None
        return records[key]

    rows, adopted, used = _index(data)

    def check_link(item, path):
        if data["type"] != "foreground@5":
            return
        key = item.get("calculation_id")
        if ref := item.get("item_id"):
            row = rows.get(ref)
            if (
                not row
                or row["state"] != "known"
                or row["unit"] != item["unit"]
                or adopted.get(ref) != key
                or (not key and row["quantity"] != item["quantity"])
            ):
                error(path, f"请按 {ref} 行的当前采用值重新计算。")
        elif key in used:
            error(path, "已采用的清单回执缺少行引用，请按 item_id 重新计算。")

    pending = []

    def check_input(item, location):
        check_link(item, location)
        key = item.get("calculation_id")
        if key and (source := lookup(key, location)):
            if key not in used:
                pending.append((source, location))
            if not matches_operand(item, source):
                error(location, "请采用上一步的未舍入输入值及单位。")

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
                check_input(item, f"{path}/inputs/{k}")

    # Report missing or stale intermediate inputs at the consuming trace.
    seen = set()
    while pending:
        record, location = pending.pop()
        key = record["calculation_id"]
        if (key, location) in seen:
            continue
        seen.add((key, location))
        for item in record["inputs"]:
            check_input(item, location)
    return errors
