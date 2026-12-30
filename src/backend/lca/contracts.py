"""Declarative output shape. Neither a node name nor any uploaded file selects it."""

from __future__ import annotations

from copy import deepcopy

from jsonpointer import JsonPointer, JsonPointerException


def check_shape(schema: dict) -> None:
    if not isinstance(schema.get("x-lca-draft", {}), dict):
        raise ValueError("x-lca-draft 必须是对象。")
    if not isinstance(id_field(schema), str) or not id_field(schema).strip():
        raise ValueError("x-lca-id 必须是非空字段名。")
    for key in ("x-lca-evidence", "x-lca-row-calculation"):
        if key in schema and not isinstance(schema[key], bool):
            raise ValueError(f"{key} 须为布尔值。")
    if "x-lca-index" in schema:
        try:
            path = schema["x-lca-index"]
            if not isinstance(path, str) or not path.startswith("/"):
                raise ValueError
            JsonPointer(path)
        except (ValueError, JsonPointerException):
            raise ValueError("x-lca-index 须为指向条目数组的 JSON Pointer。") from None
    if schema.get("x-lca-contract") not in (None, "analysis"):
        raise ValueError("未知的 x-lca-contract。")


def initial_draft(schema: dict) -> dict:
    """Copy an independent template. No implicit inventory fields on new shapes."""
    doc = deepcopy(schema.get("x-lca-draft", {}))
    for name, rule in schema.get("properties", {}).items():
        if not isinstance(rule, dict) or name in doc:
            continue
        for keyword in ("const", "default"):
            if keyword in rule:
                doc[name] = deepcopy(rule[keyword])
                break
    # Compatibility for stored inventory-shaped schemas predating templates.
    props = schema.get("properties", {})
    if (
        "x-lca-draft" not in schema
        and isinstance(props.get("data"), dict)
        and "items" in props["data"].get("properties", {})
    ):
        for name, value in {
            "id": str(doc.get("type", "document")).split("@")[0],
            "context": {},
            "data": {"items": []},
            "coverage": "partial",
            "gaps": [],
        }.items():
            if name in props:
                doc.setdefault(name, value)
    return doc


def id_field(schema: dict | None) -> str:
    return (schema or {}).get("x-lca-id", "id")


def indexed_rows(data, schema: dict | None = None) -> list:
    path = (schema or {}).get("x-lca-index", "/data/items")
    if not isinstance(data, dict):
        return []
    rows = JsonPointer(path).resolve(data, default=None)
    return rows if isinstance(rows, list) else []


def validate_index(data, schema, error):
    if "x-lca-index" not in schema:
        return
    path = schema["x-lca-index"]
    name = id_field(schema)
    seen = set()
    for i, row in enumerate(indexed_rows(data, schema)):
        key = row.get(name) if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.strip() or key in seen:
            error(f"{path}/{i}/{name}", "index", "索引条目须有唯一的非空字符串标识。")
        else:
            seen.add(key)
