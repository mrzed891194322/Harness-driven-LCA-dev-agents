"""Prepare direct foreground readings or expand calculation receipts in one draft edit."""

from __future__ import annotations

import re
from copy import deepcopy

from jsonschema import Draft202012Validator

from . import calculations, cell_evidence, text_evidence
from .definitions import validate


def options(schema):
    row = schema["$defs"]["row"]
    text = {"type": "string", "pattern": r"\S"}
    required = [
        k for k in row["required"] if k not in ("quantity", "state", "trace", "role")
    ]
    fields = {k: text for k in [*required, "reason", "parent_id"]}
    for key in ("direction", "exchange", "role", "map_as"):
        fields[key] = {"enum": row["properties"][key]["enum"]}
    fields["ref"] = {**text, "description": "如 S1#L3、S2#表名!A1 或 S3#Slide1#P2。"}
    fields["value"] = {"type": "number"}
    return {
        "items": {
            "type": "array",
            "minItems": 1,
            "maxItems": 20,
            "description": "只新增直接读数。role 默认 flow，除 parameter 外须填 direction、exchange。",
            "items": {
                "type": "object",
                "required": [*required, "ref", "value"],
                "additionalProperties": False,
                "properties": fields,
            },
        }
    }


def _direct(control, entry, aliases):
    item = {"role": "flow", **entry}
    source, _, locator = item.pop("ref").partition("#")
    sid = aliases.get(source)
    if not sid:
        raise ValueError("ref 用已绑定原件，如 S1#L3。")
    locator = locator.strip()
    value = item.pop("value")
    if not (
        text_evidence.line_locator(locator) or text_evidence.paragraph_locator(locator)
    ):
        if "!" not in locator:
            raise ValueError("ref 用行号、段落或单元格，其他定位用 path 和 fields。")
        actual = cell_evidence.read_cell(
            control.project, control.spec["metadata"], sid, locator
        )
        if value != actual:
            raise ValueError("单元格与 value 不符，请照录原值。")
    trace = dict(
        origin="source",
        actor=control.actor,
        fields=["quantity"],
        ref=f"{sid}#{locator}",
        raw=dict(value=value, unit=item["unit"]),
    )
    return dict(item, quantity=value, state="known", trace=[trace])


def plan(control, items):
    """Append verified rows only. Replaying the same evidence never mutates the draft."""
    spec = control.spec
    current = control.project.read(spec["key"])
    doc = current["data"]
    if current["revision"] != control.revision:
        raise ValueError("主稿已变更，请先用 schema.read 核对。")
    if not control.project.workspace:
        raise ValueError("请在绑定原件的工作区登记读数。")
    metadata = spec["metadata"]
    bound = {s["id"] for s in metadata["sources"]}
    aliases = {
        f"S{i}": s["id"] for i, s in enumerate(spec["sources"], 1) if s["id"] in bound
    }
    aliases.update({sid: sid for sid in aliases.values()})
    rows = list(doc["data"]["items"])
    existing = {row["id"]: row for row in rows}
    if len({entry["id"] for entry in items}) != len(items):
        raise ValueError("items 中 id 重复，每笔读数须有独立 id。")
    patch, submitted = [], []
    for entry in items:
        key = entry["id"]
        try:
            row = _direct(control, entry, aliases)
        except ValueError as exc:
            raise ValueError(f"id={key} {exc}") from exc
        submitted.append(row)
        if key in existing:
            if row != existing[key]:
                raise ValueError(
                    f"id={key} 已存在且内容不同，核稿后用 path 和 fields 修订。"
                )
            continue
        if any(dict(r, id=key) == row for r in rows):
            raise ValueError(f"id={key} 与已登记读数重复，请核对原件。")
        rows.append(row)
        patch.append(dict(op="add", path="/data/items/-", value=row))
    # Use the frozen row and grouping rules. Coverage and the delivery basis
    # are document-level decisions, verified on validate/deliver.
    schema = spec["schema"].copy()
    schema.pop("allOf", None)
    issues = validate(dict(doc, data={"items": rows}), schema, metadata)
    if not issues:
        rows = submitted
        issues = cell_evidence.check_cells(
            control.project,
            dict(type="foreground@5", data={"items": submitted}),
            metadata,
            strict_lines=True,
        )
    if issues:
        problem = issues[0]
        path = problem["path"]
        match = re.match(r"/data/items/(\d+)", path)
        if match:
            path = f"id={rows[int(match[1])]['id']}" + path[match.end() :]
        raise ValueError(f"{path} {problem['message']}")
    return patch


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
