"""Object field views and partial edits for the active JSON Schema, independent of the node."""

from __future__ import annotations

import re
from copy import deepcopy

from jsonpatch import JsonPointer, JsonPointerException
from jsonschema import Draft202012Validator
from referencing import Registry

_UNSUPPORTED = (
    "该结构不能安全地按字段操作，请读取完整 Schema 并使用原有 JSON Patch 入口。"
)


def object_path(path: str) -> str:
    """Unambiguous shorthand only. Never guess missing levels or array indices."""
    if not path or path.startswith("/"):
        return path
    parts = []
    for part in path.removeprefix("$.").split("."):
        match = re.fullmatch(r"([\w-]+)(?:\[(0|[1-9][0-9]*|)\])?", part)
        if not match:
            raise ValueError("路径须用点分字段或 JSON Pointer。")
        parts.append(match[1])
        if match[2] is not None:
            parts.append(match[2] or "-")
    return JsonPointer.from_parts(parts).path


def _pointer(path):
    try:
        if not isinstance(path, str):
            raise ValueError("path 须为 JSON Pointer 字符串。")
        ptr = JsonPointer(path)
        if len(ptr.parts) > 64:
            raise ValueError("JSON Pointer 层级过深。")
        return ptr
    except JsonPointerException as exc:
        raise ValueError("请用 JSON Pointer，根对象用空字符串。") from exc


def _merge(old, delta):
    if not isinstance(delta, dict):
        return deepcopy(delta)
    new = dict(old) if isinstance(old, dict) else {}
    for name, value in delta.items():
        if not isinstance(name, str):
            raise ValueError("字段名须为字符串。")
        new[name] = _merge(new.get(name), value)
    return new


class _View:
    def __init__(self, schema):
        self.validator = Draft202012Validator(schema, registry=Registry())
        self.refs = {}
        # Check the reference graph before evaluating conditions or following
        # property links. Do not fetch schemas, even in an unused condition.
        seen = set()

        def visit(node, stack):
            if not isinstance(node, (dict, list)):
                return
            if id(node) in stack or len(stack) > 96:
                raise ValueError("不支持递归或过深的 Schema。")
            if id(node) in seen:
                return
            seen.add(id(node))
            stack = stack | {id(node)}
            if isinstance(node, dict):
                if (
                    "$dynamicRef" in node
                    or "$recursiveRef" in node
                    or ("$id" in node and node is not schema)
                ):
                    raise ValueError(_UNSUPPORTED)
                if "$ref" in node:
                    ref = node["$ref"]
                    if not isinstance(ref, str) or not ref.startswith("#/$defs/"):
                        raise ValueError("只支持 #/$defs/ 内部引用。")
                    try:
                        target = _pointer(ref[1:]).resolve(schema)
                    except JsonPointerException as exc:
                        raise ValueError("Schema 内部引用不存在。") from exc
                    self.refs[ref] = target
                    visit(target, stack)
                node = node.values()
            for child in node:
                visit(child, stack)

        visit(schema, set())

    def active(self, rules, value):
        """Flatten only conjunctions and the branch selected by the preview."""
        out = []
        seen = set()

        def add(rule):
            if rule is True or id(rule) in seen:
                return
            if not isinstance(rule, dict):
                raise ValueError(_UNSUPPORTED)
            seen.add(id(rule))
            if "$ref" in rule:
                add(self.refs[rule["$ref"]])
            out.append(rule)
            for branch in rule.get("allOf", []):
                add(branch)
            if "if" in rule:
                condition = self.validator.evolve(schema=rule["if"])
                add(rule.get("then" if condition.is_valid(value) else "else", True))

        for rule in rules:
            add(rule)
        return out


def _children(rules, key):
    if any(
        set(r).intersection(
            ("oneOf", "anyOf", "prefixItems", "patternProperties", "dependentSchemas")
        )
        for r in rules
    ):
        raise ValueError(_UNSUPPORTED)
    if isinstance(key, int):
        return [r["items"] for r in rules if "items" in r]
    return [r["properties"][key] for r in rules if key in r.get("properties", {})]


def _locked(rules):
    return any(r.get("readOnly") is True for r in rules)


def _scope(view, schema, doc, path, values):
    """Return current and prospective target constraints, including ancestor locks."""
    parts = _pointer(path).parts
    steps = []
    parent = doc
    exists = True
    for i, token in enumerate(parts):
        if isinstance(parent, list):
            if token == "-" and i == len(parts) - 1:
                key = len(parent)
            elif re.fullmatch(r"0|[1-9][0-9]*", token) and int(token) < len(parent):
                key = int(token)
            else:
                raise ValueError("数组索引无效，新增对象请在路径末尾用 /-。")
            exists = key < len(parent)
        elif isinstance(parent, dict):
            key = token
            exists = key in parent
        else:
            raise ValueError("路径必须指向对象。")
        if not exists and i < len(parts) - 1:
            raise ValueError("上级对象或数组不存在，请先创建。")
        steps.append((parent, key))
        parent = parent[key] if exists else {}
    if not isinstance(parent, dict) or not isinstance(values, dict):
        raise ValueError("请选择对象路径并提供字段对象。")
    current = parent
    target = _merge(current, values)
    after: list = [target]
    for old, key in reversed(steps):
        copy = old.copy()
        if isinstance(copy, list) and key == len(copy):
            copy.append(after[-1])
        else:
            copy[key] = after[-1]
        after.append(copy)
    old_rules = new_rules = [schema]
    locked = False
    for old, key in steps:
        old_rules = view.active(old_rules, old)
        new_rules = view.active(new_rules, after.pop())
        locked |= _locked(old_rules + new_rules)
        old_rules = _children(old_rules, key)
        new_rules = _children(new_rules, key)
        if not new_rules:
            raise ValueError(f"Schema 未定义该层级 {key}。")
    previous = view.active(old_rules, current) if exists else []
    rules = view.active(new_rules, target)
    if not any("properties" in r for r in rules):
        raise ValueError(_UNSUPPORTED)
    return current, target, exists, previous, rules, locked or _locked(previous + rules)


def describe(schema, doc, path, values=None):
    """Preview the direct fields and currently missing keys without changing the document."""
    view = _View(schema)
    _, target, _, _, rules, locked = _scope(
        view, schema, doc, path, {} if values is None else values
    )
    required = list(
        dict.fromkeys(name for r in rules for name in r.get("required", []))
    )
    fields = {}
    for name in dict.fromkeys(name for r in rules for name in r.get("properties", {})):
        child = _children(rules, name)
        forbidden = False in child
        active = view.active([x for x in child if x is not False], target.get(name))
        spec = {
            key: r[key]
            for r in active
            for key in ("type", "description", "enum", "const")
            if key in r
        }
        if (
            "type" not in spec
            and spec.get("enum")
            and all(isinstance(v, str) for v in spec["enum"])
        ):
            spec["type"] = "string"
        if forbidden:
            spec["forbidden"] = True
        fields[name] = dict(
            **spec, required=name in required, readOnly=locked or _locked(active)
        )
    return dict(
        path=path,
        fields=fields,
        required=required,
        missing=[k for k in required if k not in target],
        readOnly=locked,
    )


def _check(view, old_rules, rules, old, new, supplied):
    if _locked(old_rules + rules):
        raise ValueError("不能改写只读字段。")
    if (
        isinstance(old, dict)
        and not isinstance(new, dict)
        or isinstance(old, list)
        and any(isinstance(x, (dict, list)) for x in old)
    ):
        raise ValueError("为保留未传字段，请按对象或数组行路径局部修改。")
    if isinstance(old, list) and old:
        prior_items = _children(old_rules, 0)
        if any(_locked(view.active(prior_items, item)) for item in old):
            raise ValueError("不能覆盖包含只读元素的数组。")
    for r in rules:
        check = r
        if isinstance(new, (list, dict)):
            check = {k: r[k] for k in ("type", "enum", "const") if k in r}
        if not view.validator.evolve(schema=check).is_valid(new):
            raise ValueError("字段值不符合 Schema 的类型、取值或约束。")
    if isinstance(new, (dict, list)):
        for key in supplied if isinstance(new, dict) else range(len(new)):
            child = _children(rules, key)
            if not child or False in child:
                raise ValueError(f"字段 {key} 未定义或不适用于当前条件。")
            prior = isinstance(old, dict) and key in old
            before = old[key] if prior else None
            previous = view.active(_children(old_rules, key), before) if prior else []
            _check(
                view,
                previous,
                view.active(child, new[key]),
                before,
                new[key],
                supplied[key],
            )


def changes(schema, doc, path, fields):
    """Plan only explicitly supplied keys. Full validation belongs to validate/deliver."""
    if not fields:
        raise ValueError("请至少提供一个字段。")
    view = _View(schema)
    old, new, exists, previous, rules, locked = _scope(view, schema, doc, path, fields)
    if locked:
        raise ValueError("不能改写只读对象。")
    _check(view, previous, rules, old, new, fields)
    if not exists:
        return [dict(op="add", path=path, value=new)]
    return [
        dict(
            op="replace" if key in old else "add",
            path=path + JsonPointer.from_parts([key]).path,
            value=new[key],
        )
        for key in fields
    ]


def find_fields(schema: dict, field: str) -> dict:
    """Find declared fields including conditional ones. Never infer an edit path."""
    view = _View(schema)
    found = []
    seen = set()

    def visit(rule, parts, conditional=False):
        if (
            not isinstance(rule, dict)
            or len(parts) > 64
            or len(found) >= 40
            or len(seen) >= 4096
        ):
            return
        token = (id(rule), parts, conditional)
        if token in seen:
            return
        seen.add(token)
        if "$ref" in rule:
            visit(view.refs[rule["$ref"]], parts, conditional)
        for name, child in rule.get("properties", {}).items():
            if name == field and len(found) < 40:
                found.append(
                    dict(
                        path=JsonPointer.from_parts(parts).path,
                        field=name,
                        conditional=conditional,
                        **(
                            {
                                k: child[k]
                                for k in (
                                    "type",
                                    "description",
                                    "readOnly",
                                    "enum",
                                    "const",
                                    "$ref",
                                )
                                if k in child
                            }
                            if isinstance(child, dict)
                            else {}
                        ),
                    )
                )
            visit(child, parts + (name,), conditional)
        visit(rule.get("items"), parts + ("-",), conditional)
        for clause in ("then", "else"):
            visit(rule.get(clause), parts, True)
        for clause in ("allOf", "anyOf", "oneOf"):
            for branch in rule.get(clause, []):
                visit(branch, parts, conditional or clause != "allOf")

    visit(schema, ())
    return dict(
        matches=found,
        limited=len(found) >= 40 or len(seen) >= 4096,
        hint="/- 表示数组元素模板，已有行请用从 0 开始的下标。",
    )


def preview(schema, doc, path, values=None):
    """Array shortcuts affect inspection only. Never turn an invalid edit into an append."""
    # Accept shorthand only for inspection, never for editing.
    if path == "/" and "" not in schema.get("properties", {}):
        path = ""
    if not path.startswith("/") and path.endswith("/-") and "/" not in path[:-2]:
        path = "/" + path
    if not path.startswith("/"):
        path = path.replace("[*]", "[]")
        if path == "$":
            path = ""
    pointer = object_path(path)
    if pointer.endswith("/*"):
        try:
            parent = _pointer(pointer[:-2]).resolve(doc)
        except JsonPointerException:
            parent = None
        if isinstance(parent, list):
            pointer = pointer[:-1] + "-"
    try:
        target = _pointer(pointer).resolve(doc)
    except JsonPointerException:
        target = None
    if isinstance(target, list):
        pointer += "/-"
    return describe(schema, doc, pointer, values)
