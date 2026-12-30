"""Expand explicit foreground receipt references before one atomic draft edit."""

from __future__ import annotations

import re
from copy import deepcopy

from jsonschema import Draft202012Validator

from . import calculations


def _rows(path, value):
    if path == "" and isinstance(value, dict):
        path, value = "/data", value.get("data")
    if path == "/data" and isinstance(value, dict):
        path, value = "/data/items", value.get("items")
    if path == "/data/items" and isinstance(value, list):
        yield from value
    elif re.fullmatch(r"/data/items/(?:-|0|[1-9][0-9]*)", path):
        yield value


def _fill(project, run, row):
    if not isinstance(row, dict) or not isinstance(row.get("trace"), list):
        return
    links = [t for t in row["trace"] if isinstance(t, dict) and "calculation_id" in t]
    for trace in links:
        if (
            trace.get("origin") != "derived"
            or not isinstance(trace.get("fields"), list)
            or "quantity" not in trace["fields"]
        ):
            continue
        fields = (
            (row, "quantity"),
            (row, "unit"),
            (trace, "formula"),
            (trace, "inputs"),
        )
        if all(key in target for target, key in fields):
            continue
        if len(links) != 1:
            raise ValueError("同一行只能采用一份计算回执。")
        try:
            record = calculations.read_record(
                calculations.directory(project, run),
                trace["calculation_id"],
                verify_precision=True,
            )
        except (TypeError, ValueError, OSError) as exc:
            raise ValueError("请提供本轮有效的 calculation_id 或重新计算。") from exc
        for target, key in fields:
            if key in target and not Draft202012Validator(
                {"const": record[key]}
            ).is_valid(target[key]):
                raise ValueError(f"{key} 与采用的计算回执不一致，请核对后再写入。")
            target[key] = record[key]


def expand(project, run, patch):
    """Only whole rows can opt in. Leave complete drafts to validate/deliver."""
    result = deepcopy(patch)
    for change in result:
        if change["op"] in ("add", "replace"):
            for row in _rows(change["path"], change.get("value")):
                _fill(project, run, row)
    return result
