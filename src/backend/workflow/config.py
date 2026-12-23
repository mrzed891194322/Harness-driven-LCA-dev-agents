"""v6 workflow package loader (harness-arch-v6 §4, D15–D18, D22).

A workflow package is ``harness/workflows/<id>/``::

    workflow.yaml                       # level 1: id, format, title, plan_file, start_rev, max_redos, nodes
    nodes/<node>/node.yaml              # level 2: requires, produces{spec, slots}, inject, redo, budget,
                                        #          orchestrator: <id>, agents: [<id>...]
    nodes/<node>/agents/<agent>.yaml    # level 3: kind orchestrator|worker|reviewer, prompt, tools, allow,
                                        #          writes (worker only), access, model, turn budget

Each level references the next by name only (D17); permissions live only in agent files (D18). Errors carry
``file:line``. The same rules back ``src/scripts/dev/lint_workflow_packages.py``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from backend.workflow import layout
from backend.workflow.errors import ConfigError
from backend.workflow.node_exits import TERMINALS

WORKFLOW_FORMAT = "workflow-package/v1"
DEFAULT_MAX_TURNS = 30
DEFAULT_MAX_NUDGES = 2
DEFAULT_MAX_REJECTIONS = 5
DEFAULT_TIMEOUT_MIN = 120.0
KINDS = ("orchestrator", "worker", "reviewer")
# D22 (O7): agent ids that collide with host-owned names under runs/<workflow>/<node>/ or terminal states.
RESERVED_AGENT_IDS = frozenset({"messages", "results", "_run", "status", "host", *TERMINALS})
RESERVED_AGENT_PREFIXES = ("attempt_",)
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

WORKFLOW_KEYS = {"id", "format", "title", "plan_file", "start_rev", "max_redos", "nodes"}
NODE_KEYS = {"id", "title", "requires", "produces", "inject", "rules_skip", "rules_trim", "user_inject", "redo",
             "budget", "orchestrator", "agents"}
ORCHESTRATOR_KEYS = {"id", "kind", "prompt", "model", "access", "max_turns", "max_nudges", "timeout_min",
                     "max_rejections"}
SUBAGENT_KEYS = ORCHESTRATOR_KEYS | {"tools", "allow", "writes"}
AGENT_LEVEL_KEYS = {"kind", "prompt", "tools", "allow", "writes", "access", "model"}


def reserved_agent_id(agent_id: str) -> bool:
    return agent_id in RESERVED_AGENT_IDS or agent_id.startswith(RESERVED_AGENT_PREFIXES)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Access(_Strict):
    """Read toggles only (write rights are ``writes`` on a worker file)."""

    read: dict[str, bool] = Field(default_factory=dict)


class AgentCfg(_Strict):
    id: str
    kind: Literal["orchestrator", "worker", "reviewer"]
    prompt: str = ""
    model: str = ""
    tools: list[str] = Field(default_factory=list)
    allow: dict[str, list[str]] = Field(default_factory=dict)  # keys = MCP server names (现 mcp_allow)
    writes: list[str] = Field(default_factory=list)  # slot names of node.yaml produces.slots
    access: Access = Field(default_factory=Access)
    max_turns: int = Field(default=DEFAULT_MAX_TURNS, ge=1)
    max_nudges: int = Field(default=DEFAULT_MAX_NUDGES, ge=0)
    timeout_min: float = Field(default=DEFAULT_TIMEOUT_MIN, gt=0)
    max_rejections: int = Field(default=DEFAULT_MAX_REJECTIONS, ge=1)
    thinking: str = ""  # host-only: GUI per-agent thinking (agent_models); never in YAML (not in the key sets)


class Produces(_Strict):
    spec: str
    slots: dict[str, str]


class Redo(_Strict):
    may_redo: list[str] | None = None  # None = any earlier node of this workflow
    criteria: list[str] = Field(default_factory=list)
    not_upstream: list[str] = Field(default_factory=list)


class Budget(_Strict):
    max_dispatches: int = Field(default=12, ge=1)  # orchestrator sends
    max_rework: int = Field(default=3, ge=0)  # reviewer rework verdicts forwarded
    max_check_retries: int = Field(default=3, ge=0, le=20)  # deliver submit rejected by product checks
    on_exhausted: Literal["failed", "blocked"] = "failed"
    recursion_limit: int | None = Field(default=None, ge=1)  # LangGraph fuse; None = derive from turn budgets
    same_tool_limit: int | None = Field(default=3, ge=0)  # consecutive identical tool calls; 0/None = off


class UserInject(_Strict):
    omit_sections: list[str] = Field(default_factory=list)


class Node(_Strict):
    workflow: str
    id: str
    title: str = ""
    requires: list[str] = Field(default_factory=list)  # artifacts/; plan/→input/plan/; previous/→input/previous/
    produces: Produces
    inject: list[str] = Field(default_factory=list)  # harness-relative rule files
    rules_skip: list[str] = Field(default_factory=list)
    rules_trim: dict[str, list[str]] = Field(default_factory=dict)
    user_inject: UserInject = Field(default_factory=UserInject)
    redo: Redo = Field(default_factory=Redo)
    budget: Budget = Field(default_factory=Budget)
    orchestrator: str
    agents: list[str]
    rev: int = 0  # host-set queue revision; never in YAML
    _cfgs: dict[str, AgentCfg] = PrivateAttr(default_factory=dict)

    @property
    def run_key(self) -> str:
        return self.id if not self.rev else f"{self.id}@rev{self.rev}"

    @property
    def run_path(self) -> str:
        """``<workflow>/<node>[@rev<k>]`` under ``workspace/runs/`` (D22, O6)."""
        return layout.run_key(self.workflow, self.run_key)

    @property
    def all_agents(self) -> list[str]:
        return [self.orchestrator, *self.agents]

    def agent(self, agent_id: str) -> AgentCfg:
        try:
            return self._cfgs[agent_id]
        except KeyError:
            raise ConfigError(f"node {self.id!r}: unknown agent {agent_id!r}") from None

    def kind(self, agent_id: str) -> str:
        return self.agent(agent_id).kind

    def agents_of(self, kind: str) -> list[str]:
        return [a for a in self.agents if self.kind(a) == kind]

    def is_writer(self, agent_id: str) -> bool:
        cfg = self.agent(agent_id)
        return cfg.kind == "worker" and bool(cfg.writes)

    def slot_path(self, slot: str) -> str:
        return self.produces.slots[slot]

    def writes_paths(self, agent_id: str) -> list[str]:
        """Artifacts-relative paths of the slots this agent may write (rev already applied)."""
        cfg = self.agent(agent_id)
        return [self.produces.slots[s] for s in cfg.writes] if cfg.kind == "worker" else []


class Workflow(_Strict):
    id: str
    format: Literal["workflow-package/v1"] = WORKFLOW_FORMAT
    title: str = ""
    plan_file: str = "main_plan.yaml"
    start_rev: Literal["zero", "next"] = "zero"
    max_redos: int = Field(default=2, ge=0, le=20)
    nodes: list[str]

    def redo_targets(self, node: Node, by_id: dict[str, Node]) -> dict[str, list[str]]:
        """Upstream deliverables available for redo in both the preview and the running workflow."""
        if not self.max_redos:
            return {}
        earlier = self.nodes[:self.nodes.index(node.id)]
        allowed = node.redo.may_redo
        return {n: list(by_id[n].produces.slots.values()) for n in earlier if allowed is None or n in allowed}

    @model_validator(mode="after")
    def _nodes(self) -> Workflow:
        if not self.nodes:
            raise ValueError("workflow has no nodes")
        return self


# ---------------------------------------------------------------- spec / rule models
from harness.tools.shared.spec_runtime.package import ProductSpec as Spec  # noqa: E402


class InjectWhen(_Strict):
    spec: str | None = None  # node produces.spec id
    kind: Literal["orchestrator", "worker", "reviewer"] | None = None
    is_writer: bool | None = None
    node_rev_gt: int | None = Field(default=None, ge=0)


class PromptItem(_Strict):
    id: str
    text: str


class Rule(_Strict):
    id: str = ""
    title: str
    description: str = ""
    enabled: bool = True
    order: int = 100
    inject_when: InjectWhen | None = None
    prompt: str = ""
    prompt_items: list[PromptItem] = Field(default_factory=list)
    _source_path: str = PrivateAttr(default="")

    @model_validator(mode="after")
    def _prompt_source(self) -> Rule:
        if not self.prompt_items and not (self.prompt or "").strip():
            raise ValueError("rule needs 'prompt' or 'prompt_items'")
        return self


# {{var}} values come from config.toml: template variable -> flat key. A missing key fails at load.
ENV_FILE = Path(__file__).resolve().parents[3] / "config.toml"  # tests point this at a temp file
TEMPLATE_ENV_KEYS: dict[str, str] = {"language": "HARNESS_LANGUAGE", "project_category": "OPENLCA_PROJECT_CATEGORY"}


def template_vars(env_file: Path | None = None) -> dict[str, str]:
    import os

    from backend.settings import parse_env_file
    from harness.tools.shared.control_openlca.category import OPENLCA_PROJECT_CATEGORY

    path = env_file or ENV_FILE
    file_values = parse_env_file(path) if path.is_file() else {}
    out: dict[str, str] = {}
    for var, key in TEMPLATE_ENV_KEYS.items():
        value = (os.environ.get(key) or file_values.get(key) or "").strip()
        if not value:
            raise ConfigError(f"{path}: {key} is not set (template variable {{{{{var}}}}})")
        out[var] = value
    if out["project_category"] != OPENLCA_PROJECT_CATEGORY:
        raise ConfigError(f"OPENLCA_PROJECT_CATEGORY must equal the locked category {OPENLCA_PROJECT_CATEGORY!r}")
    out["send_tool"] = layout.control_tool("send")
    out["deliver_tool"] = layout.control_tool("deliver")
    return out


_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_PKG_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")


def render(text: str, source: Path | str, variables: dict[str, str] | None = None) -> str:
    values = template_vars() if variables is None else variables

    def sub(match: re.Match) -> str:
        name = match.group(1)
        if name not in values:
            raise ConfigError(f"{source}: undefined template variable {{{{{name}}}}}")
        return values[name]

    return _VAR.sub(sub, text)


def render_package_text(text: str, source: Path | str, variables: dict[str, str]) -> str:
    """Delayed rendering for spec prompt templates."""

    def sub(match: re.Match) -> str:
        name = match.group(1)
        if name not in variables:
            raise ConfigError(f"{source}: undefined package variable {{{{{name}}}}}")
        return variables[name]

    return _PKG_VAR.sub(sub, text)


def package_template_vars(node: Node) -> dict[str, str]:
    out = dict(template_vars())
    out["node_id"] = node.id
    out["workflow_id"] = node.workflow
    out["for_spec"] = node.produces.spec
    for slot, rel in node.produces.slots.items():
        out[f"outputs.{slot}"] = rel
    return out


# ---------------------------------------------------------------- YAML helpers
def _load_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"missing file: {path}") from exc
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"{path}:{mark.line + 1}:{mark.column + 1}" if mark is not None else str(path)
        problem = getattr(exc, "problem", None) or str(exc)
        raise ConfigError(f"invalid YAML {where}: {problem}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


def _line_of(path: Path, pattern: str) -> str:
    """``path:line`` of the first line matching ``pattern`` (regex), else just ``path``."""
    try:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(pattern, line):
                return f"{path}:{n}"
    except OSError:
        pass
    return str(path)


def _key_at(path: Path, key: str) -> str:
    return _line_of(path, rf"^\s*{re.escape(key)}\s*:")


def _validate(model, data: dict, path: Path):
    try:
        return model.model_validate(data)
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def _strict_keys(data: dict, allowed: set[str], path: Path, level: str) -> None:
    for key in data:
        if key not in allowed:
            raise ConfigError(f"{_key_at(path, str(key))}: {level} 不允许键 {key!r}（允许：{sorted(allowed)}）")


def _check_id(agent_or_node: str, path: Path, what: str) -> None:
    if not isinstance(agent_or_node, str) or not _ID.match(agent_or_node):
        raise ConfigError(f"{path}: invalid {what} id {agent_or_node!r}")


# ---------------------------------------------------------------- package loading
def _package_layout_errors(pkg: Path) -> None:
    """I9: a package holds only workflow.yaml and nodes/<node>/{node.yaml, agents/<id>.yaml}."""
    if not pkg.is_dir():
        raise ConfigError(f"missing workflow package directory: {pkg}")
    for entry in sorted(pkg.iterdir()):
        if entry.name == "__pycache__":
            continue
        if entry.name == layout.WORKFLOW_FILE and entry.is_file():
            continue
        if entry.name == "nodes" and entry.is_dir():
            continue
        raise ConfigError(f"{entry}: 工作流包内只允许 workflow.yaml 和 nodes/（I9）")
    nodes = pkg / "nodes"
    if not nodes.is_dir():
        raise ConfigError(f"{pkg}: missing nodes/ directory")
    for node_dir in sorted(nodes.iterdir()):
        if not node_dir.is_dir():
            raise ConfigError(f"{node_dir}: nodes/ 下只允许节点目录（旧 nodes/<node>.yaml 单文件布局已废弃，I9）")
        for entry in sorted(node_dir.iterdir()):
            if entry.name == layout.NODE_FILE and entry.is_file():
                continue
            if entry.name == "agents" and entry.is_dir():
                continue
            raise ConfigError(f"{entry}: 节点目录内只允许 node.yaml 和 agents/（I9）")
        agents = node_dir / "agents"
        if not agents.is_dir():
            raise ConfigError(f"{node_dir}: missing agents/ directory")
        for entry in sorted(agents.iterdir()):
            if not (entry.is_file() and entry.suffix == ".yaml"):
                raise ConfigError(f"{entry}: agents/ 内只允许 <agent>.yaml（I9）")


def _load_agent(pkg: Path, node_id: str, agent_id: str, node_path: Path, slot: str) -> AgentCfg:
    path = pkg / "nodes" / node_id / "agents" / f"{agent_id}.yaml"
    if not path.is_file():
        raise ConfigError(f"{_key_at(node_path, slot)}: 引用的 agent 文件不存在：{path}")
    data = _load_yaml(path)
    kind = data.get("kind")
    if kind not in KINDS:
        raise ConfigError(f"{_key_at(path, 'kind')}: kind 必须是 {list(KINDS)} 之一")
    if kind == "orchestrator":
        _strict_keys(data, ORCHESTRATOR_KEYS, path, "编排者文件")
    else:
        _strict_keys(data, SUBAGENT_KEYS, path, "子 agent 文件")
        if kind == "reviewer" and "writes" in data:
            raise ConfigError(f"{_key_at(path, 'writes')}: reviewer 不得声明 writes（D3）")
    if "id" in data and data["id"] != agent_id:
        raise ConfigError(f"{_key_at(path, 'id')}: id {data['id']!r} 必须等于文件名 {agent_id!r}")
    data = {**data, "id": agent_id}
    if data.get("prompt") is None:
        data.pop("prompt", None)
    cfg = _validate(AgentCfg, data, path)
    if slot == "orchestrator" and cfg.kind != "orchestrator":
        raise ConfigError(f"{_key_at(node_path, 'orchestrator')}: orchestrator: 引用的 {path.name} 必须是 kind: orchestrator")
    if slot == "agents" and cfg.kind == "orchestrator":
        raise ConfigError(f"{_key_at(node_path, 'agents')}: agents: 不得引用 kind: orchestrator 的 {path.name}")
    if cfg.prompt:
        cfg.prompt = render(cfg.prompt, path)
    object.__setattr__(cfg, "__source__", path)
    return cfg


def _validate_tools(root: Path, node_path: Path, path: Path, cfg: AgentCfg) -> None:
    if not cfg.tools and not cfg.allow:
        return
    from harness.tools._adapter import PluginAdapterError, resolve_plugins

    for tool in cfg.tools:
        if tool == layout.CONTROL_SERVER:
            raise ConfigError(f"{_key_at(path, 'tools')}: {tool} 是宿主绑定的系统工具 server，不能写进 tools（D20）")
    try:
        plugins = resolve_plugins(root, list(cfg.tools))
    except (PluginAdapterError, ValueError) as exc:
        raise ConfigError(f"{_key_at(path, 'tools')}: {exc}") from exc
    servers = {s.name for p in plugins for s in p.mcp_servers}
    for server in cfg.allow:
        if server not in servers:
            raise ConfigError(f"{_key_at(path, 'allow')}: allow.{server} 不是该 agent tools 的 MCP server（{sorted(servers)}）")
        if any(name in layout.CONTROL_TOOLS for name in cfg.allow[server]):
            raise ConfigError(f"{_key_at(path, 'allow')}: 系统动作不能出现在 allow")


def _validate_node(root: Path, workflow: Workflow, node: Node, path: Path, spec: Spec) -> None:
    slots = node.produces.slots
    unknown = sorted(set(slots) - set(spec.outputs))
    if unknown:
        raise ConfigError(f"{_key_at(path, 'slots')}: 槽位 {unknown} 不在产物 spec {spec.id!r} 的 outputs 中")
    missing = sorted(set(spec.required_slots()) - set(slots))
    if missing:
        raise ConfigError(f"{_key_at(path, 'slots')}: produces.slots 缺少产物 spec {spec.id!r} 的必需槽位 {missing}")
    for slot, rel in slots.items():
        p = Path(rel)
        if not rel or p.is_absolute() or ".." in p.parts or p.parts[0] == "plan" or len(p.parts) < 2:
            raise ConfigError(f"{_key_at(path, slot)}: 槽位路径必须是 artifacts 下 <dir>/<entry> 形式：{rel!r}")
    covered: set[str] = set()
    for agent_id in node.agents:
        cfg = node.agent(agent_id)
        apath = getattr(cfg, "__source__", path)
        bad = sorted(set(cfg.writes) - set(slots))
        if bad:
            raise ConfigError(f"{_key_at(apath, 'writes')}: writes 槽位 {bad} 不在本节点 produces.slots 中")
        covered.update(cfg.writes)
        _validate_tools(root, path, apath, cfg)
    uncovered = sorted(set(spec.required_slots()) - covered)
    if uncovered:
        raise ConfigError(f"{_key_at(path, 'agents')}: 必需槽位 {uncovered} 没有被任何 worker 的 writes 覆盖（I4）")
    if node.redo.may_redo is not None:
        for target in node.redo.may_redo:
            if target not in workflow.nodes or workflow.nodes.index(target) >= workflow.nodes.index(node.id):
                raise ConfigError(f"{_key_at(path, 'may_redo')}: may_redo 目标 {target!r} 不是本工作流中更早的节点")
    for rel in node.inject:
        if not (root / "harness" / rel).is_file():
            raise ConfigError(f"{_line_of(path, re.escape(rel))}: inject 规则不存在：harness/{rel}")


def load_node_package(root: Path, pkg: Path, workflow: Workflow, node_id: str) -> Node:
    path = pkg / "nodes" / node_id / layout.NODE_FILE
    if not path.is_file():
        raise ConfigError(f"{_line_of(pkg / layout.WORKFLOW_FILE, re.escape(node_id))}: 节点 {node_id!r} 缺少 {path}")
    data = _load_yaml(path)
    _strict_keys(data, NODE_KEYS, path, "node.yaml")
    if "id" in data and data["id"] != node_id:
        raise ConfigError(f"{_key_at(path, 'id')}: id {data['id']!r} 必须等于节点目录名 {node_id!r}")
    orch = data.get("orchestrator")
    if not isinstance(orch, str) or not orch:
        raise ConfigError(f"{_key_at(path, 'orchestrator')}: orchestrator: 必填，且是单个 agent id 字符串（D17）")
    agents = data.get("agents")
    if not isinstance(agents, list) or not agents or not all(isinstance(a, str) and a for a in agents):
        raise ConfigError(f"{_key_at(path, 'agents')}: agents: 必填，且是至少 1 个子 agent id 的列表（D17）")
    if len(set(agents)) != len(agents):
        raise ConfigError(f"{_key_at(path, 'agents')}: agents: 有重复 id")
    if orch in agents:
        raise ConfigError(f"{_key_at(path, 'agents')}: agents: 不得包含编排者 {orch!r}")
    for agent_id in (orch, *agents):
        _check_id(agent_id, path, "agent")
        if reserved_agent_id(agent_id):
            raise ConfigError(f"{_line_of(path, re.escape(agent_id))}: agent id {agent_id!r} 是保留名（D22）")
    files = {p.stem for p in (pkg / "nodes" / node_id / "agents").glob("*.yaml")}
    extra = sorted(files - {orch, *agents})
    if extra:
        raise ConfigError(f"{pkg / 'nodes' / node_id / 'agents' / (extra[0] + '.yaml')}: agent 文件未被 node.yaml 引用（D17）")
    cfgs = {orch: _load_agent(pkg, node_id, orch, path, "orchestrator")}
    for agent_id in agents:
        cfgs[agent_id] = _load_agent(pkg, node_id, agent_id, path, "agents")
    node = _validate(Node, {**data, "id": node_id, "workflow": workflow.id}, path)
    node._cfgs = cfgs
    spec = load_spec(root, node.produces.spec)
    _validate_node(root, workflow, node, path, spec)
    return node


def load_workflow_package(root: Path, pkg: Path) -> tuple[Workflow, list[Node]]:
    """Load + validate one package directory (the official location or a staging copy)."""
    _package_layout_errors(pkg)
    path = pkg / layout.WORKFLOW_FILE
    data = _load_yaml(path)
    _strict_keys(data, WORKFLOW_KEYS, path, "workflow.yaml")
    if "id" in data and data["id"] != pkg.name:
        raise ConfigError(f"{_key_at(path, 'id')}: id {data['id']!r} 必须等于目录名 {pkg.name!r}")
    if data.get("format", WORKFLOW_FORMAT) != WORKFLOW_FORMAT:
        raise ConfigError(f"{_key_at(path, 'format')}: format 必须是 {WORKFLOW_FORMAT!r}")
    nodes = data.get("nodes")
    if not isinstance(nodes, list) or not all(isinstance(n, str) and n for n in nodes):
        raise ConfigError(f"{_key_at(path, 'nodes')}: nodes 必须是节点短名列表（D17）")
    if len(set(nodes)) != len(nodes):
        raise ConfigError(f"{_key_at(path, 'nodes')}: nodes 有重复")
    for n in nodes:
        _check_id(n, path, "node")
    workflow = _validate(Workflow, {**data, "id": pkg.name}, path)
    present = {p.name for p in (pkg / "nodes").iterdir() if p.is_dir()}
    extra = sorted(present - set(nodes))
    if extra:
        raise ConfigError(f"{pkg / 'nodes' / extra[0]}: 节点目录未被 workflow.yaml 引用（D17）")
    return workflow, [load_node_package(root, pkg, workflow, n) for n in nodes]


def load_workflow(root: Path, name: str) -> tuple[Workflow, list[Node]]:
    for base in layout.workflow_scan_dirs():
        pkg = root / base / name
        if (pkg / layout.WORKFLOW_FILE).is_file():
            return load_workflow_package(root, pkg)
    raise ConfigError(f"workflow {name!r}: missing harness/workflows/{name}/workflow.yaml")


def load_node(root: Path, workflow: str, node_id: str) -> Node:
    wf, nodes = load_workflow(root, workflow)
    for node in nodes:
        if node.id == node_id:
            return node
    raise ConfigError(f"workflow {workflow!r} has no node {node_id!r}")


def list_workflows(root: Path) -> list[str]:
    found: set[str] = set()
    for base in layout.workflow_scan_dirs():
        folder = root / base
        if folder.is_dir():
            found.update(p.parent.name for p in folder.glob(f"*/{layout.WORKFLOW_FILE}"))
    return sorted(found)


def load_spec(root: Path, spec_id: str) -> Spec:
    from harness.tools.shared.spec_runtime.package import load_product_spec

    return load_product_spec(root, spec_id)


def load_rule(root: Path, rel: str) -> Rule:
    """``rel`` is harness-relative, e.g. ``rules/lca/method.yaml``."""
    path = root / "harness" / rel
    rule = _validate(Rule, _load_yaml(path), path)
    rule.id = rule.id or rel
    object.__setattr__(rule, "_source_path", rel)
    for item in rule.prompt_items:
        item.text = render(item.text, path)
    if rule.prompt:
        rule.prompt = render(rule.prompt, path)
    if rule.prompt_items:
        rule.prompt = assemble_rule_prompt(rule)
    return rule


def assemble_rule_prompt(rule: Rule, *, skip_item_ids: set[str] | None = None) -> str:
    skip = skip_item_ids or set()
    if rule.prompt_items:
        return "\n".join(f"- {item.text.strip()}" for item in rule.prompt_items if item.id not in skip)
    return rule.prompt.strip()


def _rule_ref_match(rule_rel: str, entry: str) -> bool:
    entry = (entry or "").strip()
    if not entry:
        return False
    norm = rule_rel.replace("\\", "/")
    if norm.startswith("spec:"):
        return entry in (norm, norm.partition("/")[2])
    if entry == norm or entry == norm.split("harness/", 1)[-1]:
        return True
    return norm.endswith("/" + entry) or norm.endswith(entry)


def merged_rules_policy(node: Node, agent: str | None = None) -> tuple[set[str], dict[str, set[str]]]:
    skip_files = {e.strip() for e in node.rules_skip if e.strip()}
    trim: dict[str, set[str]] = {}
    for src, ids in node.rules_trim.items():
        trim.setdefault(src, set()).update(ids)
    return skip_files, trim


def rule_skipped(rule_rel: str, skip_files: set[str]) -> bool:
    return any(_rule_ref_match(rule_rel, entry) for entry in skip_files)


def rule_trim_ids(rule_rel: str, trim: dict[str, set[str]]) -> set[str]:
    out: set[str] = set()
    for key, ids in trim.items():
        if _rule_ref_match(rule_rel, key):
            out.update(ids)
    return out


def inject_when_matches(node: Node, agent: str, gate: InjectWhen | None) -> bool:
    if gate is None:
        return True
    if gate.kind is not None and node.kind(agent) != gate.kind:
        return False
    if gate.is_writer is not None and gate.is_writer != node.is_writer(agent):
        return False
    if gate.spec and node.produces.spec != gate.spec:
        return False
    if gate.node_rev_gt is not None and node.rev <= gate.node_rev_gt:
        return False
    return True


def load_global_rules(root: Path, *, node: Node | None = None, agent: str | None = None) -> list[Rule]:
    folder = root / layout.RULES_GLOBAL
    rules = [load_rule(root, str(p.relative_to(root / "harness"))) for p in sorted(folder.glob("*.yaml"))]
    rules = [r for r in rules if r.enabled]
    if node is not None and agent is not None:
        rules = [r for r in rules if inject_when_matches(node, agent, r.inject_when)]
    else:
        rules = [r for r in rules if r.inject_when is None]
    return sorted(rules, key=lambda r: (r.order, r.id))
