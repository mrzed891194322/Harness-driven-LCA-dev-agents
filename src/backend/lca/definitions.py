"""Load, validate and freeze public LCA definitions. No model or MCP process starts here."""

from __future__ import annotations

import json
import math
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field

from harness.tools._adapter import load_plugin

from . import tool_groups
from .contracts import check_shape, validate_index
from .mapping import validate_mapping
from .storage import safe_id


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AgentFile(Definition):
    task: str = Field(min_length=1)
    # A plain list of roles, or {role: short collaboration note}.
    contacts: list[str] | dict[str, str] = []
    tools: list[str]
    model: str = ""


class Role(AgentFile):
    grouped: bool = False
    tools: list[str] = []
    # Compiled from tools. None identifies historical inline roles and frozen runs.
    controls: list[str] | None = None
    write: list[str] = []
    shared_notes: list[Literal["read", "write"]] = []
    mapping_tools: Literal["legacy", "compact", "candidates"] = "legacy"
    review: bool = False


class Delivery(Definition):
    by: str


class PlanField(Definition):
    id: str
    label: str
    required: bool = False
    placeholder: str = ""
    options: dict[str, str] | None = Field(default=None, min_length=1)


class Node(Definition):
    id: str
    order: int = 100
    title: str
    description: str = ""
    fields: list[PlanField] = []
    common_prompt: str = ""
    experts: dict[str, str] = Field(default_factory=dict)
    output: str
    inputs: dict[str, str] = {}
    entry: str
    delivery: Delivery | None = None
    agents: dict[str, Role]
    budget: int = Field(default=30, ge=1, le=300)

    def snapshot(self):
        data = self.model_dump(exclude={"inputs"})
        for role in data["agents"].values():
            if role.get("grouped"):
                role["operations"] = list(
                    tool_groups.public_names(
                        role["controls"],
                        role["tools"],
                        has_source="read_source" in role["controls"],
                    ).values()
                )
            else:
                role.pop("grouped", None)
            if role["controls"] is not None:
                for key in ("write", "shared_notes", "mapping_tools", "review"):
                    del role[key]
        return data


class PlanTemplate(Definition):
    id: str
    title: str
    description: str = ""
    target: str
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
    check_shape(schema)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError(f"{file.stem}: {exc.message}") from exc
    return schema


_CONTROLS = frozenset(
    """
    read read_source read_receipt inspect_schema validate edit review
    set_summary declare_no_data add_flows add_observations add_parameters
    add_missing add_missing_observations add_missing_parameters
    add_grouped_flows add_grouped_subtotal group_items
    adopt_calculated_flow adopt_calculated_observation adopt_calculated_parameter
    add_derived_flow add_derived_observation add_derived_parameter
    correct_item remove_item
    help shared_read shared_write send deliver pause check_next
    map_record map_candidates map_select map_defer map_summary build_model
""".split()
)


def contact_names(contacts) -> list[str]:
    """Role names from either contacts form, keeping the declared order."""
    if isinstance(contacts, dict):
        return list(contacts)
    return list(contacts or [])


def format_contacts(contacts, grouped: bool = False) -> str:
    """One rendering of contacts, shared by the opening prompt and check_next."""
    notes = contacts if isinstance(contacts, dict) else {}
    parts = []
    for name in contact_names(contacts):
        note = notes.get(name)
        parts.append(f"{name}：{note.strip()}" if isinstance(note, str) and note.strip() else name)
    if grouped:
        return "协作约定\n" + "\n".join("- " + part for part in parts)
    return "可联系：" + ", ".join(parts)


_READ_GRANTS = {
    "draft": "read",
    "source": "read_source",
    "receipt": "read_receipt",
}


def _mounts(groups: dict) -> list[str]:
    """Compile service groups into the same grants as existing saved projects."""
    tools = []
    for server, operations in groups.items():
        if not isinstance(server, str) or not isinstance(operations, list):
            raise ValueError("tools 须按服务名列出操作列表。")
        for op in operations:
            if (
                server == "harness_control"
                and isinstance(op, dict)
                and set(op) == {"read"}
            ):
                targets = op["read"]
                if (
                    not isinstance(targets, list)
                    or not targets
                    or any(
                        not isinstance(t, str) or t not in _READ_GRANTS for t in targets
                    )
                ):
                    raise ValueError(
                        "read 只接受 draft、source、receipt 中的读取目标。"
                    )
                tools.extend(_READ_GRANTS[t] for t in targets)
            elif not isinstance(op, str) or "." in op:
                raise ValueError(f"{server} 下应填写操作短名。")
            elif server == "harness_control":
                if op in _READ_GRANTS.values():
                    raise ValueError(
                        "请用 read: [draft, source] 等形式指定所需读取目标。"
                    )
                tools.append(op)
            else:
                tools.append(f"{server}.{op}")
    return tools


def _agent_file(folder: Path, name: str) -> Role:
    file = folder / "agents" / (safe_id(name) + ".yaml")
    if file.resolve() != file.absolute() or not file.is_file():
        raise ValueError(f"请提供本节点的 agents/{name}.yaml，不能使用符号链接")
    raw = _definition(file)
    grouped = False
    if isinstance(raw.get("tools"), dict):
        grouped = bool(raw["tools"].keys() & tool_groups.GROUPS)
        raw["tools"] = (tool_groups.compile_groups if grouped else _mounts)(
            raw["tools"]
        )
    agent = AgentFile.model_validate(raw)
    controls = [tool for tool in agent.tools if "." not in tool]
    unknown = set(controls) - _CONTROLS
    if unknown or len(set(agent.tools)) != len(agent.tools):
        raise ValueError(f"{name}: 未知或重复工具 {sorted(unknown)}")
    if "help" in controls and not grouped:
        raise ValueError(f"{name}: 请在分组配置 tools.workflow 中挂载 help")
    if agent.contacts and "send" not in controls:
        raise ValueError(f"{name}: 配置联系人需要挂载 send")
    if "read" not in controls and any(
        t.startswith("map_")
        or t in {
            "inspect_schema",
            "edit",
            "validate",
            "review",
            "deliver",
            "set_summary",
            "declare_no_data",
            "add_flows",
            "add_observations",
            "add_parameters",
            "add_missing",
            "add_missing_observations",
            "add_missing_parameters",
            "add_grouped_flows",
            "add_grouped_subtotal",
            "group_items",
            "adopt_calculated_flow",
            "adopt_calculated_observation",
            "adopt_calculated_parameter",
            "add_derived_flow",
            "add_derived_observation",
            "add_derived_parameter",
            "correct_item",
            "remove_item",
        }
        for t in controls
    ):
        raise ValueError(f"{name}: 主稿操作需要挂载 read")
    return Role(
        **agent.model_dump(exclude={"tools"}),
        grouped=grouped,
        controls=controls,
        tools=[t for t in agent.tools if "." in t],
    )


def _node(file: Path, shared: str) -> Node:
    raw = _definition(file)
    agents = raw.get("agents")
    if isinstance(agents, list):
        if "delivery" in raw:
            raise ValueError("交卷权只在 Agent 的 tools 中配置 deliver")
        compiled = {name: _agent_file(file.parent, name) for name in agents}
        if len(compiled) != len(agents):
            raise ValueError("Agent 名称重复")
        owners = [
            name
            for name, agent in compiled.items()
            if "deliver" in (agent.controls or [])
        ]
        if len(owners) != 1:
            raise ValueError("需要唯一交卷人，恰好一个 Agent 挂载 deliver")
        raw.update(agents=compiled, delivery={"by": owners[0]})
    elif isinstance(agents, dict):
        # Historical projects used inline roles or an explicit file reference.
        for name, role in list(agents.items()):
            if isinstance(role, dict) and set(role) == {"file"}:
                ref = file.parent / "agents" / (safe_id(name) + ".yaml")
                if (
                    role["file"] != f"agents/{name}.yaml"
                    or ref.absolute() != ref.resolve()
                ):
                    raise ValueError("角色引用必须为 agents/<id>.yaml")
                agents[name] = role = _definition(ref)
            if isinstance(role, dict) and ("controls" in role or "grouped" in role):
                raise ValueError("请通过 agents 列表和工具挂载声明权限")
    raw["common_prompt"] = "\n".join(
        filter(None, (shared, raw.get("description"), _prompt_file(file.parent)))
    )
    return Node.model_validate(raw)


def _prompt_file(folder: Path) -> str:
    path = folder / "common.md"
    if path.resolve() != path.absolute():
        raise ValueError("公共提示词不能使用符号链接")
    return path.read_text("utf8").strip() if path.exists() else ""


def expert_prompt(root: Path, key: str) -> str:
    """Read a registered method, never a path supplied by the caller."""
    path = root / "harness" / "prompt" / "expert" / (safe_id(key) + ".md")
    if path.absolute() != path.resolve() or not path.is_file():
        raise ValueError(f"专家提示词不存在或路径无效：{key}")
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        raise ValueError(f"专家提示词为空：{key}")
    return text


def _check_node(node: Node, schemas: dict, root: Path):
    for key, label in node.experts.items():
        safe_id(key)
        if not label.strip():
            raise ValueError(f"专家提示词缺少名称：{key}")
    if node.output not in schemas or node.entry not in node.agents:
        raise ValueError(f"{node.id}: output 或 entry 无效")
    if node.inputs:
        raise ValueError(f"{node.id}: 新建任务只读取所选资料，请移除 inputs。")
    if node.delivery is None and len(node.agents) == 1:
        node.delivery = Delivery(by=node.entry)
    if node.delivery is None or node.delivery.by not in node.agents:
        raise ValueError(f"{node.id}: 需要唯一交卷人 delivery.by")
    from .pi import business_bindings

    for key, agent in node.agents.items():
        safe_id(key)
        if agent.controls is not None and any(
            t.startswith("map_") for t in agent.controls
        ):
            if schemas[node.output].get("properties", {}).get("type", {}).get(
                "const"
            ) not in ("mapping@4", "model@1"):
                raise ValueError(f"{key}: 映射工具仅供 mapping@4 或 model@1")
        if "build_model" in (agent.controls or []):
            if schemas[node.output].get("properties", {}).get("type", {}).get(
                "const"
            ) != "model@1" or not {
                "read",
                "read_source",
                "read_receipt",
                "edit",
            }.issubset(agent.controls or []):
                raise ValueError(
                    f"{key}: build_model 仅限有主稿、原件、回执读取和编辑权的 model@1 岗位。"
                )
        if agent.write not in ([], [node.output]):
            raise ValueError(f"{node.id}/{key}: 只能写当前声明的主稿")
        if agent.mapping_tools != "legacy" and (
            schemas[node.output].get("properties", {}).get("type", {}).get("const")
            != "mapping@4"
            or bool(agent.write) != (agent.mapping_tools == "compact")
        ):
            raise ValueError(
                "映射简化工具仅供 mapping@4。compact 需要主稿写权限，candidates 只允许补候选，不可并授主稿写权限。"
            )
        if set(agent.contacts) - (set(node.agents) - {key}):
            raise ValueError(f"{node.id}/{key}: 联系人未知或指向自己")
        if "file_reader.read" in agent.tools:
            raise ValueError("统一阅读入口请用 reader 组授权。")
        if agent.tools:
            business_bindings(root, agent.tools)
        if agent.grouped and "read_source" in (agent.controls or ()):
            business_bindings(root, ["file_reader.read"])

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
    if not any(
        a.write or {"edit", "map_record"}.intersection(a.controls or [])
        for a in node.agents.values()
    ):
        raise ValueError(f"{node.id}: 没有获准编辑主稿的作者")


class Catalog:
    def __init__(self, root: Path):
        self.root = root
        self.schemas: dict[str, dict] = {}
        self.nodes: dict[str, Node] = {}
        self.plans: dict[str, PlanTemplate] = {}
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
        shared = _prompt_file(roots[0] / "public")
        for key, file in discover("nodes", "*/node.yaml"):
            node = _node(file, shared)
            if key != node.id:
                raise ValueError(f"{file.name}: ID 与目录不一致")
            _check_node(node, self.schemas, root)
            self.nodes[key] = node
            if len({safe_id(x.id) for x in node.fields}) != len(node.fields):
                raise ValueError(f"{key}: 计划字段重复")
            self.plans[key] = PlanTemplate(
                id=key,
                title=node.title,
                description=node.description,
                target=key,
                fields=node.fields,
            )
        # Read legacy personal templates only. A new node needs no second registration.
        for key, file in discover("workflows", "*.yaml"):
            if self.origins.get(f"nodes/{key}") == "builtin":
                raise ValueError(f"扩展 ID 冲突 {key}")
            raw = _definition(file)
            # Projects created from the old bundled template may still reference
            # the retired normalizer. Never schedule it for a new request.
            if raw.get("prepare") in ({}, {"external": "normalize-foreground"}):
                del raw["prepare"]
            flow = PlanTemplate.model_validate(raw)
            if key in self.nodes and flow.target != key:
                raise ValueError(f"旧计划与节点 ID 冲突 {key}")
            if key != flow.id or flow.target not in self.nodes:
                raise ValueError(f"{key}: 旧计划 ID 或目标无效")
            if len({safe_id(x.id) for x in flow.fields}) != len(flow.fields):
                raise ValueError(f"{key}: 计划字段重复")
            self.plans[key] = flow

    def public(self):
        # Keep old definitions resolvable for saved plans and personal templates.
        # A deployment that has not installed the combined node keeps its menu.
        retired = {
            key
            for key in ("mapping", "system_lci")
            if self.origins.get("nodes/model") == "builtin"
            and self.origins.get(f"nodes/{key}") == "builtin"
        }
        plans = sorted(
            (plan for plan in self.plans.values() if plan.id not in retired),
            key=lambda plan: self.nodes[plan.target].order,
        )
        targets = dict.fromkeys(plan.target for plan in plans)
        outputs = {self.nodes[key].output for key in targets}
        return {
            "workflows": [
                {
                    **f.model_dump(),
                    "prepare": "",  # Kept for older panel clients.
                    "output": self.nodes[f.target].output,
                    "nodes": [f.target],
                }
                for f in plans
            ],
            "nodes": [self.nodes[key].snapshot() for key in targets],
            "schemas": [k for k in self.schemas if k not in retired or k in outputs],
            "tools": self.tools,
            "origins": self.origins,
        }


_GROUP_CONTRACTS = ("foreground@4", "foreground@5")
_RAW_CONTRACTS = ("foreground@3", *_GROUP_CONTRACTS)
_AMOUNT_CONTRACTS = ("foreground@2", *_RAW_CONTRACTS)


def mapping_eligible(data: dict) -> list[str]:
    """Project the declared mapping choice of a validated inventory, in row order."""
    rows = data["data"]["items"]
    if data["type"] not in _GROUP_CONTRACTS:
        return [row["id"] for row in rows]
    # Walk only the branches opened by their ancestors. Keep document order
    # for the result even when a child appears before its parent.
    children: dict[str | None, list[dict]] = {}
    for row in rows:
        children.setdefault(row.get("parent_id"), []).append(row)
    pending = children.pop(None, [])
    selected = set()
    while pending:
        row = pending.pop()
        if row.get("map_as") == "components":
            pending.extend(children.pop(row["id"], []))
        elif row["role"] in ("flow", "total", "component"):
            selected.add(row["id"])
    return [row["id"] for row in rows if row["id"] in selected]


def validate(
    data: Any, schema: dict, metadata: dict | None = None, *, draft=False
) -> list[dict]:
    """Pure structural checks; no business decisions, dispatch or network access."""
    meta = metadata or {}
    type_rule = schema.get("properties", {}).get("type")
    contract = type_rule.get("const") if isinstance(type_rule, dict) else None
    out = []

    def error(path, code, message):
        if len(out) < 40:
            out.append({"path": path, "code": code, "message": message})

    def finite(value, path):
        if isinstance(value, float) and not math.isfinite(value):
            error(path, "finite", "数量必须为有限数字")

    for e in Draft202012Validator(schema).iter_errors(data):
        path = "".join(
            "/" + str(x).replace("~", "~0").replace("/", "~1") for x in e.absolute_path
        )
        message = e.message[:400]
        if contract in _AMOUNT_CONTRACTS:
            if e.validator == "contains" and path.endswith("/trace"):
                message = "known 行须说明 quantity 的依据。推算须附 inputs 数组（name、quantity、unit）。"
            if e.validator == "maxContains" and path.endswith("/trace"):
                message = (
                    "同一行 quantity 最多采用一条计算回执。其他试算请留在计算档案中。"
                )
            if e.validator == "not" and path.endswith("/unit"):
                message = "此处需交付基准总量的单位。请将原始速率写入 trace.inputs，再按基准换算。"
            if e.validator == "not" and "/inputs/" in path:
                message = (
                    "同行原始读数用 observation，跨行引用用 item_id，不能同时填写。"
                )
        error(path, e.validator, message)
        if len(out) >= 40:
            return out
    if not out and isinstance(data, dict):
        if schema.get("x-lca-contract") == "analysis":
            from .analysis_contract import validate_analysis

            validate_analysis(data, meta, error)
        if contract not in ("foreground@5", "mapping@4"):
            validate_index(data, schema, error)
    if not out and contract == "model@1":
        from .model_contract import check_structure, mapping_view

        check_structure(data, meta, error)
        data = mapping_view(data)
        contract = "mapping@4"
    if (
        out
        or not isinstance(data, dict)
        or contract
        not in (
            "foreground@1",
            *_AMOUNT_CONTRACTS,
            "mapping@1",
            "mapping@2",
            "mapping@3",
            "mapping@4",
        )
    ):
        return out
    rows = data["data"]["items"]
    known = set(meta.get("source_ids", []))
    seen = set()
    if contract == "foreground@5":
        from . import foreground_selection

        requested = foreground_selection.user_choices(meta)
        inherited = meta.get("selection_sources", {})
    if contract in _AMOUNT_CONTRACTS and "reference_flow" in data:
        finite(data["reference_flow"]["quantity"], "/reference_flow/quantity")
    for i, row in enumerate(rows):
        path = f"/data/items/{i}"
        if row["id"] in seen:
            error(path + "/id", "duplicate", "条目 ID 重复")
        seen.add(row["id"])
        if contract != "mapping@1":
            finite(row["quantity"], path + "/quantity")
        else:  # Historical mapping@1 only.
            if (
                "inventory_ids" in meta
                and row["inventory_id"] not in meta["inventory_ids"]
            ):
                error(path + "/inventory_id", "reference", "清单行不存在")
            elif (
                "mapping_ids" in meta
                and row["state"] in ("matched", "proxy")
                and row["inventory_id"] not in meta["mapping_ids"]
            ):
                error(
                    path + "/inventory_id",
                    "mapping",
                    "参数、原始观测或未选用的汇总口径不能标为 matched 或 proxy。",
                )
            if "selected" in row and row["selected"] not in {
                c["id"] for c in row["candidates"]
            }:
                error(path + "/selected", "reference", "选定项不在候选中")
        if contract in _RAW_CONTRACTS:
            _check_observations(row, path, error, finite)
        if contract == "foreground@5":
            foreground_selection.check(
                row,
                path,
                error,
                coverage=data["coverage"],
                requested=requested.get(row["id"]),
                inherited=inherited.get(row["id"]),
                final=not draft,
            )
        for j, t in enumerate(row["trace"]):
            if contract in _AMOUNT_CONTRACTS:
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
    if contract == "foreground@5" and not draft:
        for key in (requested.keys() | inherited.keys()) - seen:
            error("/data/items", "selection", f"请保留已有候选来源的条目 {key}。")
    if contract in ("mapping@2", "mapping@3", "mapping@4"):
        validate_mapping(data, meta, error)
    if contract in _GROUP_CONTRACTS and not out:
        _check_relations(rows, error)
    if meta.get("conversion") and not out and not mapping_eligible(data):
        error("/data/items", "empty_input", "转换交接至少需要一条交付基准下的清单流。")
    return out


def _check_relations(rows, error):
    """Check links by ID, independent of row order. Grouping is not a calculation."""
    by_id = {row["id"]: row for row in rows}
    parents = {row["parent_id"] for row in rows if "parent_id" in row}
    groups = TopologicalSorter()
    dependencies = TopologicalSorter()
    for i, row in enumerate(rows):
        path = f"/data/items/{i}"
        if parent := row.get("parent_id"):
            if by_id.get(parent, {}).get("role") != "total":
                error(path + "/parent_id", "reference", "上级须为本清单中的 total 行。")
            groups.add(row["id"], parent)
        if row.get("map_as") == "components" and row["id"] not in parents:
            error(
                path + "/map_as",
                "reference",
                "选择分项映射时至少需要一个直属分项或小计。",
            )
        for j, trace in enumerate(row["trace"]):
            for k, item in enumerate(trace.get("inputs", [])):
                if "item_id" not in item:
                    continue
                location = f"{path}/trace/{j}/inputs/{k}"
                other = by_id.get(item["item_id"])
                if not other or other["state"] != "known":
                    error(
                        location + "/item_id",
                        "reference",
                        "item_id 须指向本清单中已有的 known 行。",
                    )
                    continue
                dependencies.add(row["id"], other["id"])
                if item["unit"] != other["unit"]:
                    error(
                        location + "/unit", "adoption", "跨行输入须沿用引用行的单位。"
                    )
                if receipt := item.get("calculation_id"):
                    if not any(
                        t.get("calculation_id") == receipt for t in other["trace"]
                    ):
                        error(
                            location + "/calculation_id",
                            "reference",
                            "引用行未采用此计算回执。",
                        )
                elif item["quantity"] != other["quantity"]:
                    error(
                        location + "/quantity",
                        "adoption",
                        "跨行输入须与引用行 quantity 一致，引用未舍入值请附该行的 calculation_id。",
                    )
    for graph, label in ((groups, "汇总"), (dependencies, "计算")):
        try:
            graph.prepare()
        except CycleError as exc:
            error(
                "/data/items",
                "cycle",
                label + "不能自引或循环引用：" + " → ".join(exc.args[1])[:300],
            )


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
        if field == "quantity" and (row["state"] != "known" or "evidence_id" in trace):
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
                hint = "本行没有同名原始读数。"
                if "role" in row:
                    hint += "引用其他行的 quantity 请改用 item_id。"
                error(location + "/observation", "reference", hint)
            elif (item["quantity"], item["unit"]) != readings[field]:
                error(
                    location, "adoption", "计算输入须与引用读数的采用值及原单位一致。"
                )


if __name__ == "__main__":
    from backend.services.project_paths import PROJECT_ROOT

    print(json.dumps(Catalog(PROJECT_ROOT).public(), ensure_ascii=False, indent=2))
