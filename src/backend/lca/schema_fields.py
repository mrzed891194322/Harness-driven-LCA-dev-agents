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


def _check(view, old_rules, rules, old, new, supplied, *, within_item=False):
    if _locked(old_rules + rules):
        raise ValueError("不能改写只读字段。")
    nested_row_list = (
        within_item
        and isinstance(old, list)
        and isinstance(new, list)
        and any(isinstance(x, (dict, list)) for x in old)
    )
    if (
        isinstance(old, dict)
        and not isinstance(new, dict)
        or isinstance(old, list)
        and any(isinstance(x, (dict, list)) for x in old)
        and not nested_row_list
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
                within_item=within_item,
            )


def changes(schema, doc, path, fields, *, within_item=False):
    """Plan only explicitly supplied keys. Full validation belongs to validate/deliver."""
    if not fields:
        raise ValueError("请至少提供一个字段。")
    view = _View(schema)
    old, new, exists, previous, rules, locked = _scope(view, schema, doc, path, fields)
    if locked:
        raise ValueError("不能改写只读对象。")
    _check(view, previous, rules, old, new, fields, within_item=within_item)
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

    def summary(node):
        if not isinstance(node, dict):
            return {}
        base = view.refs.get(node.get("$ref"))
        if isinstance(base, dict):
            node = {**base, **node}
        keys = ("type", "description", "readOnly", "enum", "const", "required", "$ref")
        info = {k: node[k] for k in keys if k in node}
        if isinstance(node.get("properties"), dict):
            info["fields"] = list(node["properties"])
        return info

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
            if name == field and len(found) < 40 and child is not False:
                # Return short definitions even when the field is a reference
                # or an array of scalars with no object to preview.
                info = summary(child)
                if isinstance(child, dict) and "items" in child:
                    info["items"] = summary(child["items"])
                found.append(
                    dict(
                        path=JsonPointer.from_parts(parts).path,
                        field=name,
                        conditional=conditional,
                        **info,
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
        hint="/- 表示数组元素模板。",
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


def inspect_pointer(schema, key, path):
    """Read-only notations. A real top-level property wins over the draft name."""
    if isinstance(path, str) and path.startswith("#"):
        path = path[1:]
    if isinstance(path, str) and path not in ("", "/") and path.endswith("/"):
        path = path.rstrip("/")
    if path in (".", "$", "/") and path not in schema.get("properties", {}):
        return ""
    if key and key not in schema.get("properties", {}):
        if path in (key, key + "/"):
            return ""
        if path.startswith(key + "/"):
            path = path[len(key) :]
        elif path.startswith(key + "."):
            path = path[len(key) + 1 :]
    if "/" in path and not path.startswith("/"):
        path = "/" + path
    return object_path(path.replace("[*]", "[]") if not path.startswith("/") else path)


def lookup(schema, key, field, parent=None) -> dict:
    """Query by name, optionally constrained to a declared parent/template."""
    result = find_fields(schema, field)
    if not result["matches"] and parent is None and ("/" in field or "." in field):
        return definition_at(schema, inspect_pointer(schema, key, field))
    if parent is not None:
        path = inspect_pointer(schema, key, parent)
        # Object arrays may be given as the collection or its row template.
        parts = _pointer(path).parts
        parents = {path, path + "/-"}
        if any(p.isdecimal() or p == "*" for p in parts):
            parents.add(
                JsonPointer.from_parts(
                    "-" if p.isdecimal() or p == "*" else p for p in parts
                ).path
            )
        result["matches"] = [m for m in result["matches"] if m["path"] in parents]
    if not result["matches"]:
        result["hint"] = (
            "此处未找到。只传 field 查所有位置。"
            if parent is not None
            else "未找到该字段，用 path 空串查顶层。"
        )
    return result


def _definition_summary(schema, node, path, field):
    view = _View(schema)
    base = view.refs.get(node.get("$ref")) if isinstance(node, dict) else None
    merged = {**base, **node} if isinstance(base, dict) and isinstance(node, dict) else node
    info = {}
    if isinstance(merged, dict):
        for key in ("type", "description", "readOnly", "enum", "const", "required", "$ref"):
            if key in merged:
                info[key] = merged[key]
        if isinstance(merged.get("properties"), dict):
            info["fields"] = list(merged["properties"])
        if "items" in merged:
            item = merged["items"]
            item_base = view.refs.get(item.get("$ref")) if isinstance(item, dict) else None
            item_node = (
                {**item_base, **item} if isinstance(item_base, dict) else item
            )
            if isinstance(item_node, dict):
                info["items"] = {
                    k: item_node[k]
                    for k in ("type", "description", "enum", "$ref")
                    if k in item_node
                }
                if isinstance(item_node.get("properties"), dict):
                    info["items"]["fields"] = list(item_node["properties"])
    return dict(path=path, field=field, **info)


def definition_at(schema, path) -> dict:
    parts = list(_pointer(path).parts)
    if parts and parts[0] == "$defs":
        defs = schema.get("$defs")
        if not isinstance(defs, dict) or len(parts) < 2 or parts[1] not in defs:
            raise ValueError("此处未找到该字段。用 field 查名称，或用 path 空串查顶层。")
        node = defs[parts[1]]
        walked = ["$defs", parts[1]]
        for token in parts[2:]:
            if not isinstance(node, dict):
                raise ValueError("此处未找到该字段。用 field 查名称，或用 path 空串查顶层。")
            view = _View(schema)
            if "$ref" in node:
                node = view.refs.get(node["$ref"], node)
            if token in ("-", "*"):
                node = node.get("items") if isinstance(node, dict) else None
            elif isinstance(node, dict) and token in node.get("properties", {}):
                node = node["properties"][token]
            elif isinstance(node, dict) and token in node:
                node = node[token]
            else:
                raise ValueError("此处未找到该字段。用 field 查名称，或用 path 空串查顶层。")
            walked.append(token)
        if not isinstance(node, dict):
            raise ValueError("此处未找到该字段。用 field 查名称，或用 path 空串查顶层。")
        pointer = JsonPointer.from_parts(walked).path
        return dict(
            matches=[_definition_summary(schema, node, pointer, walked[-1])],
            limited=False,
            hint="这是 Schema 内部定义，不是主稿可写路径。",
        )
    if parts and parts[-1] in ("-", "*"):
        parts.pop()
    if not parts:
        raise ValueError("用 field 查字段，或用 path 空串查顶层。")
    field = parts.pop()
    # A numeric array position is not itself a property. If the row
    # doesn't exist, return its template, clearly marked as a definition.
    if parts and field.isdecimal():
        parent = JsonPointer.from_parts(parts[:-1]).path
        arrays = lookup(schema, None, parts[-1], parent)
        matches = [m for m in arrays["matches"] if m.get("type") == "array"]
        if matches:
            return dict(
                matches=matches,
                limited=arrays["limited"],
                hint="仅显示数组定义，不确认该行存在。",
            )
    result = (
        lookup(schema, None, field, JsonPointer.from_parts(parts).path)
        if parts
        else find_fields(schema, field)
    )
    if not result["matches"]:
        raise ValueError("此处未找到该字段。用 field 查名称，或用 path 空串查顶层。")
    return result


def plan_edit(schema, doc, args):
    """Resolve an explicitly named row on the revision the writer last read."""
    from .contracts import id_field, indexed_rows

    if set(args) == {"changes"}:
        return args["changes"]
    path = object_path(args.get("path", ""))
    if "item_id" in args or "remove_id" in args:
        name = id_field(schema)
        item_id = args.get("item_id", args.get("remove_id"))
        indices = [
            i
            for i, row in enumerate(indexed_rows(doc, schema))
            if isinstance(row, dict) and row.get(name) == item_id
        ]
        if len(indices) != 1:
            raise ValueError("条目 ID 不存在或重复。请用 read(index=true) 核对。")
        row_path = f"{schema['x-lca-index']}/{indices[0]}"
        if set(args) == {"item_id", "changes"}:
            # JSON Pointer parts are relative to the selected row. Parsing the
            # suffix first prevents a numeric suffix from selecting another row.
            return [
                dict(op, path=row_path + _pointer(op["path"]).path)
                for op in args["changes"]
            ]
        if set(args) == {"remove_id"}:
            return [dict(op="remove", path=row_path)]
        if not path and args.get("fields", {}).get(name, item_id) != item_id:
            raise ValueError(f"保留原行 {name}，只传要修改的字段。")
        path = row_path + path
    if "fields" not in args or set(args) - {"fields", "path", "item_id"}:
        raise ValueError("顶层只传 fields，子对象另传 path。")
    return changes(
        schema, doc, path, args["fields"], within_item="item_id" in args
    )


def guard_edit(schema, before, after, patch, *, remove_id=None, item_id=None):
    """Enforce identities on the actual locked revision, including ancestor patches."""
    from .contracts import id_field, indexed_rows

    for key, rule in schema.get("properties", {}).items():
        if not isinstance(rule, dict):
            continue
        frozen = rule.get("readOnly") or ("const" in rule and key in before)
        if frozen and (
            before.get(key) != after.get(key) or (key in before) != (key in after)
        ):
            raise ValueError(f"{key} 由系统维护，请保留原值。")
    index = schema.get("x-lca-index")
    if not index:
        return
    if "id" in schema.get("x-lca-draft", {}) and before.get("id") != after.get("id"):
        raise ValueError("保留主稿 id，条目编号写在行内。")
    if before.keys() - after.keys() and any(not op["path"] for op in patch):
        raise ValueError("整稿替换会丢字段。请只传 fields 修改顶层字段。")

    old = indexed_rows(before, schema)
    new = indexed_rows(after, schema)
    if _pointer(index).resolve(before, default=None) is not None and not isinstance(
        _pointer(index).resolve(after, default=None), list
    ):
        raise ValueError("保留条目数组。请用 item_id 修改行。")
    name = id_field(schema)

    def identity(row):
        return row.get(name) if isinstance(row, dict) else None

    ids = [identity(row) for row in new]
    if any(not isinstance(k, str) or not k.strip() for k in ids) or len(
        set(ids)
    ) != len(ids):
        raise ValueError(f"每行须有唯一的 {name}。已有行用 item_id 和 fields 修改。")
    expected = [
        identity(row) for row in old if remove_id is None or identity(row) != remove_id
    ]
    if ids[: len(expected)] != expected:
        raise ValueError(
            "不能换行、改编号或按下标删除。改行用 item_id，删行只传 remove_id。"
        )
    # A sequence of patches must not exploit index shifts or replace a whole
    # list. The named-row operation resolves against the original revision.
    for op in patch:
        path = op["path"]
        if (
            path.startswith(index + "/")
            and path != index + "/-"
            and item_id is None
            and remove_id is None
        ):
            raise ValueError("改行用 item_id 和 fields，删行只传 remove_id。")
        if old and not path and old != new:
            raise ValueError("不能整稿替换已有条目，请传 item_id 和 fields。")
        if old and path and (path == index or index.startswith(path + "/")):
            raise ValueError("已有条目，请用 item_id 和 fields 修改，保留其余行。")


def repair_hint(schema, doc, problem):
    """Use only an actual index path and its current row, never validation text."""
    from .contracts import id_field, indexed_rows

    index = schema.get("x-lca-index")
    path = problem.get("path")
    if not index or not isinstance(path, str) or not path.startswith(index + "/"):
        return {}
    number, _, field = path[len(index) + 1 :].partition("/")
    rows = indexed_rows(doc, schema)
    if not re.fullmatch(r"[0-9]{1,9}", number) or int(number) >= len(rows):
        return {}
    row = rows[int(number)]
    key = row.get(id_field(schema)) if isinstance(row, dict) else None
    if not isinstance(key, str) or not key.strip() or len(key) > 64:
        return {}
    if sum(isinstance(r, dict) and r.get(id_field(schema)) == key for r in rows) != 1:
        return {}
    contract = schema.get("properties", {}).get("type", {})
    model = isinstance(contract, dict) and contract.get("const") == "model@1"
    if model and path.startswith("/data/items/"):
        tips = (
            "映射行请用 mapping.record(replace=true)、mapping.select 或 mapping.defer 修订，"
            "不要手写 selected 或 adoption。"
        )
    elif field and "/" in field:
        root = field.split("/", 1)[0]
        tips = (
            f"用 item_id 和 fields 修订该行，嵌套字段写成 fields={{'{root}': {{...}}}}，"
            f"不要把路径写进键名。"
        )
    else:
        tips = f"用 item_id 和 fields 修订该行{('的 ' + field[:56]) if field else ''}。"
    return {"item_id": key, "tips": tips}
