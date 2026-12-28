"""Load, validate and freeze public LCA definitions. No model or MCP process starts here."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field

from harness.tools._adapter import load_plugin

from .storage import safe_id


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Role(Definition):
    task: str = Field(min_length=1)
    contacts: list[str] = []
    tools: list[str] = []
    write: list[str] = []
    review: bool = False
    model: str = ""


class Delivery(Definition):
    by: str


class Node(Definition):
    id: str
    title: str
    output: str
    inputs: dict[str, str] = {}
    entry: str
    delivery: Delivery | None = None
    agents: dict[str, Role]
    budget: int = Field(default=30, ge=1, le=300)


class PlanField(Definition):
    id: str
    label: str
    required: bool = False
    placeholder: str = ""


class Workflow(Definition):
    id: str
    title: str
    description: str = ""
    target: str
    prepare: dict[str, str] = {}
    fields: list[PlanField] = []


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError(f"配置中重复的键，第 {node.start_mark.line + 1} 行")
        return result


def _definition(file: Path) -> dict:
    try:
        raw = yaml.load(file.read_text("utf8"), Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"{file.name}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{file.name} 须为对象")
    return raw


def _refs(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ("$ref", "$dynamicRef") and not str(v).startswith("#"):
                raise ValueError("Schema 仅允许本地片段引用")
            _refs(v)
    if isinstance(value, list):
        for v in value:
            _refs(v)


def load_schema(file: Path) -> dict:
    if file.resolve() != file.absolute():
        raise ValueError("Schema 不能使用符号链接")
    schema = json.loads(file.read_bytes())
    if not isinstance(schema, dict):
        raise ValueError("Schema 须为对象")
    _refs(schema)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError(f"{file.stem}: {exc.message}") from exc
    return schema


def _check_node(node: Node, schemas: dict, root: Path):
    if node.output not in schemas or node.entry not in node.agents:
        raise ValueError(f"{node.id}: output 或 entry 无效")
    if node.inputs not in ({}, {"inventory": "foreground"}):
        raise ValueError(f"{node.id}: 本版仅支持只读 inventory 输入")
    if node.delivery is None and len(node.agents) == 1:
        node.delivery = Delivery(by=node.entry)
    if node.delivery is None or node.delivery.by not in node.agents:
        raise ValueError(f"{node.id}: 需要唯一交卷人 delivery.by")
    from .pi import business_bindings

    for key, agent in node.agents.items():
        safe_id(key)
        if agent.write not in ([], [node.output]):
            raise ValueError(f"{node.id}/{key}: 只能写当前声明的主稿")
        if set(agent.contacts) - (set(node.agents) - {key}):
            raise ValueError(f"{node.id}/{key}: 联系人未知或指向自己")
        if agent.tools:
            business_bindings(root, agent.tools)

    # Static reachability only. Never prescribe the route taken in a run.
    def reach(start):
        seen, work = set(), [start]
        while work:
            key = work.pop()
            if key not in seen:
                seen.add(key)
                work.extend(node.agents[key].contacts)
        return seen

    if reach(node.entry) != set(node.agents):
        raise ValueError(f"{node.id}: 存在入口无法联系的角色")
    if any(node.delivery.by not in reach(k) for k in node.agents):
        raise ValueError(f"{node.id}: 存在无法回到交卷人的角色")
    if not any(a.write for a in node.agents.values()):
        raise ValueError(f"{node.id}: 没有获准编辑主稿的作者")


class Catalog:
    def __init__(self, root: Path):
        self.root = root
        self.schemas: dict[str, dict] = {}
        self.nodes: dict[str, Node] = {}
        self.workflows: dict[str, Workflow] = {}
        self.origins: dict[str, str] = {}
        self.tools: list[str] = []
        roots = (root / "harness", root / ".local/harness")

        def discover(kind, pattern):
            for source in roots:
                for file in sorted((source / kind).glob(pattern)):
                    key = safe_id(file.parent.name if "/" in pattern else file.stem)
                    if key.startswith("input-") or f"{kind}/{key}" in self.origins:
                        raise ValueError(f"扩展 ID 冲突或保留字 {kind}/{key}")
                    if file.resolve() != file.absolute():
                        raise ValueError(f"定义不能使用符号链接 {kind}/{key}")
                    self.origins[f"{kind}/{key}"] = (
                        "personal" if source == roots[1] else "builtin"
                    )
                    yield key, file

        for key, file in discover("tools", "*/.mcp.json"):
            load_plugin(file.parents[3], key)
            self.tools.append(key)
        for key, file in discover("schemas", "*.json"):
            self.schemas[key] = load_schema(file)
        for key, file in discover("nodes", "*/node.yaml"):
            raw = _definition(file)
            agents = raw.get("agents")
            if isinstance(agents, dict):
                for name, role in list(agents.items()):
                    if isinstance(role, dict) and set(role) == {"file"}:
                        ref = file.parent / "agents" / (safe_id(name) + ".yaml")
                        if (
                            role["file"] != f"agents/{name}.yaml"
                            or ref.absolute() != ref.resolve()
                        ):
                            raise ValueError("角色引用必须为 agents/<id>.yaml")
                        agents[name] = _definition(ref)
            node = Node.model_validate(raw)
            if key != node.id:
                raise ValueError(f"{file.name}: ID 与目录不一致")
            _check_node(node, self.schemas, root)
            self.nodes[key] = node
        for key, file in discover("workflows", "*.yaml"):
            flow = Workflow.model_validate(_definition(file))
            if (
                key != flow.id
                or flow.target not in self.nodes
                or set(flow.prepare) - {"external"}
            ):
                raise ValueError(f"{key}: 工作流 ID、目标或前置声明无效")
            target = self.nodes[flow.target]
            if len({safe_id(x.id) for x in flow.fields}) != len(flow.fields):
                raise ValueError(f"{key}: 计划字段重复")
            for name in flow.prepare.values():
                prep = self.nodes.get(name)
                if (
                    not prep
                    or prep == target
                    or prep.inputs
                    or prep.output != target.inputs.get("inventory", target.output)
                ):
                    raise ValueError(f"{key}: 转换节点及目标类型不匹配")
            self.workflows[key] = flow

    def public(self):
        return {
            "workflows": [
                {
                    **f.model_dump(),
                    "prepare": f.prepare.get("external", ""),
                    "output": self.nodes[f.target].output,
                    "inventory": bool(self.nodes[f.target].inputs),
                    "nodes": [*f.prepare.values(), f.target],
                }
                for f in self.workflows.values()
            ],
            "nodes": [n.model_dump() for n in self.nodes.values()],
            "schemas": list(self.schemas),
            "tools": self.tools,
            "origins": self.origins,
        }


def validate(data: Any, schema: dict, metadata: dict | None = None) -> list[dict]:
    """Pure structural checks; no business decisions, dispatch or network access."""
    meta = metadata or {}
    type_rule = schema.get("properties", {}).get("type")
    contract = type_rule.get("const") if isinstance(type_rule, dict) else None
    out = []

    def error(path, code, message):
        out.append({"path": path, "code": code, "message": message})

    def finite(value, path):
        if isinstance(value, float) and not math.isfinite(value):
            error(path, "finite", "数量必须为有限数字")

    for e in Draft202012Validator(schema).iter_errors(data):
        path = "".join(
            "/" + str(x).replace("~", "~0").replace("/", "~1") for x in e.absolute_path
        )
        message = e.message[:400]
        if contract in ("foreground@2", "foreground@3"):
            if e.validator == "contains" and path.endswith("/trace"):
                message = "known 行须说明 quantity 的依据。推算须附 inputs 数组（name、quantity、unit）。"
            if e.validator == "not" and path.endswith("/unit"):
                message = "此处需交付基准总量的单位。请将原始速率写入 trace.inputs，再按基准换算。"
        error(path, e.validator, message)
        if len(out) >= 40:
            return out
    if (
        out
        or not isinstance(data, dict)
        or contract not in ("foreground@1", "foreground@2", "foreground@3", "mapping@1")
    ):
        return out
    rows = data["data"]["items"]
    known = set(meta.get("source_ids", []))
    seen = set()
    if contract in ("foreground@2", "foreground@3") and "reference_flow" in data:
        finite(data["reference_flow"]["quantity"], "/reference_flow/quantity")
    if meta.get("conversion") and not rows:
        error("/data/items", "empty_input", "没有能交给目标节点的条目，请补充资料")
    for i, row in enumerate(rows):
        path = f"/data/items/{i}"
        if row["id"] in seen:
            error(path + "/id", "duplicate", "条目 ID 重复")
        seen.add(row["id"])
        if contract != "mapping@1":
            finite(row["quantity"], path + "/quantity")
        else:
            if (
                "inventory_ids" in meta
                and row["inventory_id"] not in meta["inventory_ids"]
            ):
                error(path + "/inventory_id", "reference", "清单行不存在")
            if "selected" in row and row["selected"] not in {
                c["id"] for c in row["candidates"]
            }:
                error(path + "/selected", "reference", "选定项不在候选中")
        if contract == "foreground@3":
            _check_observations(row, path, error, finite)
        for j, t in enumerate(row["trace"]):
            if contract in ("foreground@2", "foreground@3"):
                for k, original in enumerate(t.get("inputs", [])):
                    finite(
                        original["quantity"], f"{path}/trace/{j}/inputs/{k}/quantity"
                    )
            if (
                t["origin"] == "source"
                and "source_ids" in meta
                and t["ref"].split("#", 1)[0] not in known
            ):
                error(f"{path}/trace/{j}/ref", "reference", "资料 ID 未绑定")
        if len(out) >= 40:
            break
    return out


def _check_observations(row, path, error, finite):
    """Compare explicit values only. No OCR, inference, formula evaluation or routing."""
    readings = {}
    for i, trace in enumerate(row["trace"]):
        if trace["origin"] != "source":
            continue
        pointer = f"{path}/trace/{i}"
        field = trace["fields"][0]
        raw = trace["raw"]
        value = raw["value"]
        unit = raw.get("unit")
        finite(value, pointer + "/raw/value")
        if field in readings:
            error(pointer + "/fields/0", "duplicate", "同一行的原始读数须分别命名。")
        if change := trace.get("correction"):
            candidate = change["value"]
            finite(candidate, pointer + "/correction/value")
            if isinstance(candidate, str) != isinstance(value, str):
                error(
                    pointer + "/correction/value",
                    "type",
                    "修正与原值须同为数值或同为文本。",
                )
            if change["decision"] == "adopted":
                value = candidate
        readings[field] = (value, unit)
        if field == "quantity" and isinstance(value, str):
            error(pointer + "/raw/value", "type", "原文数量必须是数值并附原单位。")
        if field == "quantity" and row["state"] != "known":
            continue
        if isinstance(row.get(field), (int, float, str)) and (
            row[field] != value or (field == "quantity" and row["unit"] != unit)
        ):
            error(
                path + "/" + field,
                "adoption",
                "直接摘录的字段与采用值不一致。保留 raw，另记 correction。换算时给原读数独立名称，另列 derived。",
            )

    for i, trace in enumerate(row["trace"]):
        for j, item in enumerate(trace.get("inputs", [])):
            field = item.get("observation")
            if not field:
                continue
            location = f"{path}/trace/{i}/inputs/{j}"
            if field not in readings:
                error(location + "/observation", "reference", "本行没有同名原始读数。")
            elif (item["quantity"], item["unit"]) != readings[field]:
                error(
                    location, "adoption", "计算输入须与引用读数的采用值及原单位一致。"
                )


if __name__ == "__main__":
    from backend.services.project_paths import PROJECT_ROOT

    print(json.dumps(Catalog(PROJECT_ROOT).public(), ensure_ascii=False, indent=2))
