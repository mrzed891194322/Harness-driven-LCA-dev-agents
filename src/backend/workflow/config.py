"""v5 configuration: workflows, nodes, agents, flow graph, specs.

An orchestration lists nodes in order (outer queue). Orch files may live under
``harness/workflows/orchestrations/`` or ``.benchmark/{bom,lci}/harness/workflows/orchestrations/``.
API start still uses the file stem (``workflow: bom-extract-03``); ``list_workflows`` scans
both orch folders. Inside YAML, ``nodes:`` and ``produces.spec`` must be
**repo-root-relative paths** (e.g. ``harness/specs/lca-bom.yaml``); no short-name
lookup and no extras-first fallback. Absolute paths and ``..`` are rejected.

Each node YAML declares requires / produces / inject / agents / flow / accept.
``flow`` is the inner LangGraph: edges ``{from, when?, to, max?}`` over the node's agents
and the terminals done / failed / blocked / redo_upstream (WORKFLOW_DESIGN §2); omitted = default_flow.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from backend.workflow import layout

from backend.workflow.node_exits import TERMINALS
from backend.workflow.outcome_effects import OutcomeFlag

# Submit enums by deliver.submit kind; a conditional edge's `when` must be one of these (WORKFLOW_DESIGN §3).
# artifact routing: assign_* are non-terminal (orchestrator hub); done|blocked|redo_upstream terminal.
# Legacy routing enums (deprecated: binding-driven evaluate uses spec submit outcomes).
SUBMIT_VALUES = {
    "artifact": ("done", "blocked", "redo_upstream", "assign_executor", "assign_reviewer"),
    "verdict": ("approve", "reject", "approve_redo_upstream", "terminate"),
    "assistant": ("done", "blocked"),
}
SUBMIT_FIELD = {"artifact": "status", "verdict": "verdict", "assistant": "status"}

_FLOWS_DIR = Path(__file__).resolve().parents[3] / "harness" / "workflows" / "flows"


class ConfigError(ValueError):
    """Invalid v5 configuration."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Access(_Strict):
    read: dict[str, bool] = Field(default_factory=dict)
    write: dict[str, bool] = Field(default_factory=dict)


class Tools(_Strict):
    mcp: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    mcp_allow: dict[str, list[str]] = Field(default_factory=dict)


    @field_validator("mcp_allow")
    @classmethod
    def lifecycle_is_host_bound(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        if any("submit" in names for names in value.values()):
            raise ValueError("submit is host-bound and cannot appear in mcp_allow")
        return value


class Agent(_Strict):
    agent: str = ""  # template short name or repo-rel path; "" = inline definition
    spec: str | dict[str, Any] | None = None
    model: str = ""
    thinking: str = ""
    max_turns: int | None = Field(default=None, ge=1)  # per-node override of the template's deliver.max_turns (Q1)
    tools: Tools = Field(default_factory=Tools)
    rules: list[str] = Field(default_factory=list)
    rules_skip: list[str] = Field(default_factory=list)
    rules_trim: dict[str, list[str]] = Field(default_factory=dict)
    access: Access = Field(default_factory=Access)
    _definition: "AgentDef | None" = PrivateAttr(default=None)

    @property
    def definition(self) -> "AgentDef":
        """The resolved agent template (prompt / access / deliver); set by load_node."""
        if self._definition is None:
            raise ConfigError(f"agent {self.agent!r} is not resolved (load nodes with load_node / load_workflow)")
        return self._definition


class Edge(_Strict):
    from_: str = Field(alias="from")
    when: str | None = None  # submit enum value of the `from` agent; None = unconditional
    to: str
    max: int | None = Field(default=None, ge=1)  # required on back edges (edges inside a cycle)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Flow(_Strict):
    start: str = "executor"
    # Node-wide agent-turn cap removed (was max_steps). Use per-agent max_turns + fuses below.
    recursion_limit: int | None = Field(default=None, ge=1)  # LangGraph fuse; None = derive from agent budgets
    same_tool_limit: int | None = Field(default=3, ge=0)  # consecutive identical tool calls; 0/None = off
    max_check_retries: int = Field(default=3, ge=0, le=20)  # host-check failures sent back to the writer
    on_exhausted: Literal["failed", "blocked"] = "failed"
    edges: list[Edge]


DEFAULT_MAX_TURNS = 30  # per-agent turn budget default (Deliver.max_turns / assistant fallback)
DEFAULT_MAX_NUDGES = 2
DEFAULT_MAX_REJECTIONS = 5
DEFAULT_TIMEOUT_MIN = 120.0


def default_flow(agents: dict) -> dict:
    """Flow when a node omits ``flow`` — loaded from ``harness/workflows/flows/default-*.yaml``."""
    keys = set(agents)
    if {"orchestrator", "executor", "reviewer"} <= keys:
        path = _FLOWS_DIR / "default-trio.yaml"
    elif "reviewer" in agents:
        path = _FLOWS_DIR / "default-pair.yaml"
    else:
        path = _FLOWS_DIR / "default-thin.yaml"
    data = _load_yaml(path)
    if not isinstance(data.get("edges"), list):
        raise ConfigError(f"{path}: default flow needs edges")
    return data


class Produce(_Strict):
    spec: str = ""  # empty: the executor agent's deliver.spec
    path: str  # relative to workspace/artifacts, e.g. "bom" or "bom/bom.json"
    output: str = ""  # package output slot; legacy uses implicit ``main``


class UserInject(_Strict):
    omit_sections: list[str] = Field(default_factory=list)


class Node(_Strict):
    id: str
    title: str = ""
    requires: list[str] = Field(default_factory=list)  # paths relative to workspace/artifacts
    produces: list[Produce] = Field(default_factory=list)
    inject: list[str] = Field(default_factory=list)  # extra rules files (harness-relative)
    rules_skip: list[str] = Field(default_factory=list)
    rules_trim: dict[str, list[str]] = Field(default_factory=dict)
    user_inject: UserInject = Field(default_factory=UserInject)
    agents: dict[str, Agent]
    flow: Flow
    accept: list[str] = Field(default_factory=list)  # spec ids whose checks gate the reviewer
    rev: int = 0  # host-set queue revision: rev k writes <name>.rev<k>.<ext>, runs/<id>@rev<k>/; never in YAML

    @property
    def run_key(self) -> str:
        return self.id if not self.rev else f"{self.id}@rev{self.rev}"

    def kind(self, agent: str) -> str | None:
        """deliver.submit: ``artifact`` | ``verdict`` | ``None`` (assistant, no submit)."""
        deliver = self.agents[agent].definition.deliver
        return deliver.submit if deliver is not None else None

    def role(self, agent: str) -> str:
        k = self.kind(agent)
        if k == "artifact":
            return "executor"
        if k == "verdict":
            return "reviewer"
        return "assistant"

    @property
    def primary(self) -> str:
        """唯一主 agent：deliver.submit == artifact（validate_flow 保证恰一）。"""
        for name in self.agents:
            if self.kind(name) == "artifact":
                return name
        raise ConfigError(f"node {self.id!r}: no primary (artifact) agent")

    def is_primary(self, agent: str) -> bool:
        """主交卷者：仅 primary 可对节点产物 submit。"""
        return self.kind(agent) == "artifact"

    def is_writer(self, agent: str) -> bool:
        """产物写权：``access.write.produces``（模板 + 节点 override 合并）。与 ``is_primary`` 正交。"""
        from backend.workflow.access import produces_write_enabled

        return produces_write_enabled(self, agent)

    def outgoing(self, agent: str) -> list[Edge]:
        return [e for e in self.flow.edges if e.from_ == agent]

    def spec_binding_ref(self, agent: str) -> str | dict[str, Any]:
        from backend.workflow.legacy_binding_adapter import infer_spec_ref

        ag = self.agents[agent]
        ref = ag.spec if ag.spec is not None else ag.definition.spec
        if ref is not None:
            return ref
        ref, _implicit = infer_spec_ref(self, agent)
        if ref is None:
            raise ConfigError(f"node {self.id!r} agent {agent!r}: spec_binding_missing")
        return ref

    def spec_binding(self, root: Path, agent: str, *, implicit_warnings: list[str] | None = None) -> Spec:
        from backend.workflow.legacy_binding_adapter import infer_spec_ref, resolve_spec_ref

        ag = self.agents[agent]
        ref = ag.spec if ag.spec is not None else ag.definition.spec
        implicit = False
        if ref is None:
            ref, implicit = infer_spec_ref(self, agent)
            if implicit and implicit_warnings is not None:
                implicit_warnings.append("legacy_implicit_spec_binding")
        if ref is None:
            raise ConfigError(f"node {self.id!r} agent {agent!r}: spec_binding_missing")
        path = resolve_spec_ref(self, agent, ref, root=root)
        return load_spec(root, path)


def validate_flow(node: Node, path: Path, root: Path) -> None:
    """Graph checks that need resolved agents; every error carries ``file:line``."""
    def where(pattern: str) -> str:
        return _line_of(path, pattern)

    def edge_loc(edge: Edge) -> str:
        """Line of the i-th ``from:`` key = the i-th edge (inline or block YAML)."""
        i = next(k for k, e in enumerate(node.flow.edges) if e is edge)
        try:
            hits = [n for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                    if re.search(r"(^|[{,\s-])[\"']?from[\"']?\s*:", line)]
        except OSError:
            hits = []
        return f"{path}:{hits[i]}" if i < len(hits) else where(r"^\s*edges:")

    flow, agents = node.flow, node.agents
    if flow.start not in agents:
        raise ConfigError(f"{where(r'^\s*start:')}: flow.start {flow.start!r} is not an agent of the node")
    states = set(agents) | set(TERMINALS)
    graph: dict[str, set[str]] = {}
    seen: set[tuple[str, str | None]] = set()
    for edge in flow.edges:
        loc = edge_loc(edge)
        if edge.from_ not in agents:
            raise ConfigError(f"{loc}: edge from unknown agent {edge.from_!r} (agents: {', '.join(agents)})")
        if edge.to not in states:
            raise ConfigError(f"{loc}: edge to unknown state {edge.to!r} (agents or {', '.join(TERMINALS)})")
        kind = node.kind(edge.from_)
        if edge.when is not None:
            bucket = kind if kind is not None else "assistant"
            allowed = _flow_when_allowed(root, node, edge.from_, bucket)
            if allowed is None or edge.when not in allowed:
                raise ConfigError(
                    f"{loc}: when {edge.when!r} is not a {bucket} submit value "
                    f"{allowed or ()}"
                )
        if (edge.from_, edge.when) in seen:
            raise ConfigError(f"{loc}: duplicate edge {edge.from_}/{edge.when or '(unconditional)'}")
        seen.add((edge.from_, edge.when))
        graph.setdefault(edge.from_, set()).add(edge.to)
        if edge.to == "redo_upstream" and kind == "artifact":
            raise ConfigError(f"{loc}: redo_upstream must be approved by a verdict agent (redo_needs_reviewer)")
    for agent in agents:
        whens = [e.when for e in node.outgoing(agent)]
        if None in whens and len(whens) > 1:
            raise ConfigError(f"{where(rf'from:\s*{re.escape(agent)}\b')}: {agent!r} mixes an unconditional edge with `when` edges")

    def reach(src: str) -> set[str]:
        out, stack = set(), [src]
        while stack:
            cur = stack.pop()
            for nxt in graph.get(cur, ()):
                if nxt not in out:
                    out.add(nxt)
                    stack.append(nxt)
        return out

    reachable = reach(flow.start) | {flow.start}
    if not reachable & {"done"}:
        raise ConfigError(f"{where(r'^\s*(flow|edges):')}: flow cannot reach done")
    if not any(e.to == "done" for e in flow.edges):
        raise ConfigError(f"{where(r'^\s*(flow|edges):')}: flow needs at least one edge to done")
    for state in reachable - set(TERMINALS):
        if not graph.get(state):
            raise ConfigError(f"{where(rf'^\s*{re.escape(state)}:')}: agent {state!r} has no outgoing edge")
    # back edges = edges into an agent on the current DFS path from start (edge order), incl. self-loops
    back: list[Edge] = []
    on_path: list[str] = []
    done_states: set[str] = set()

    def dfs(state: str) -> None:
        on_path.append(state)
        for edge in node.outgoing(state):
            if edge.to in on_path:
                back.append(edge)
            elif edge.to in agents and edge.to not in done_states:
                dfs(edge.to)
        on_path.pop()
        done_states.add(state)

    dfs(flow.start)
    for edge in back:
        if edge.max is None:
            loc = edge_loc(edge)
            raise ConfigError(f"{loc}: back edge {edge.from_} -> {edge.to} needs `max: <n>`")
    _validate_results_terminal_edges(root, node, path)


def _flow_when_allowed(root: Path, node: Node, agent: str, bucket: str) -> tuple[str, ...] | None:
    base = SUBMIT_VALUES.get(bucket)
    if base is None:
        return None
    try:
        whens = {e.when for e in node.outgoing(agent) if e.when}
        spec = node.spec_binding(root, agent)
        from harness.tools.shared.spec_runtime.binding import compile_binding

        binding = compile_binding(spec, sorted(whens), root=root)
        return tuple(sorted(set(base) | set(binding.outcomes.keys())))
    except ConfigError:
        return base


def _validate_results_terminal_edges(root: Path, node: Node, path: Path) -> None:
    """I2: results-form agents must not route directly to workflow terminals."""
    for agent in node.agents:
        try:
            bound = node.spec_binding(root, agent)
        except ConfigError:
            continue
        if bound.form != "results":
            continue
        for edge in node.outgoing(agent):
            if edge.to in TERMINALS:
                raise ConfigError(
                    f"{path}: I2 results agent {agent!r} cannot have terminal edge when={edge.when!r} to={edge.to!r}"
                )


def back_edge_rounds(node: Node) -> int:
    """GUI "最多 N 轮": 1 + the largest back-edge max into the start agent."""
    maxes = [e.max or 0 for e in node.flow.edges if e.to == node.flow.start and e.max]
    return 1 + max(maxes, default=0)


class Workflow(_Strict):
    id: str
    title: str = ""
    nodes: list[str]
    # Plan file the GUI/API writes under artifacts/plan/ (revise workflows use revise_plan.md).
    plan_file: str = "main_plan.yaml"
    # Approved redo_upstream requests per run (0 = never redo).
    max_redos: int = Field(default=2, ge=0, le=20)
    # "next": every node starts at rev = 1 + its highest existing rev and keeps all artifacts (revise-lca).
    start_rev: Literal["zero", "next"] = "zero"

    @field_validator("nodes")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("workflow has no nodes")
        if len(set(value)) != len(value):
            raise ValueError("duplicate node in workflow")
        return value


class Upstream(_Strict):
    may_redo: list[str] | None = None  # allowed redo targets (None = any earlier node)
    criteria: list[str] = Field(default_factory=list)
    not_upstream: list[str] = Field(default_factory=list)


class InjectWhen(_Strict):
    spec: str | None = None
    delivery_form: DeliveryForm | None = None
    outcome_enabled: list[str] | None = None
    outcome_flag: OutcomeFlag | None = None
    is_writer: bool | None = None
    node_rev_gt: int | None = Field(default=None, ge=0)


class Spec(_Strict):
    id: str
    path: str = ""  # repo-root-relative path of the YAML file or package dir
    format: Literal["legacy", "package"] = "legacy"
    version: str = ""
    form: DeliveryForm = "workspace"
    prompt: str = ""  # legacy: rendered description; package: empty (use templates)
    prompt_template: str = ""
    usage_template: str = ""
    prompt_status: str | None = None
    schema_: dict | None = None
    checks: list[dict] = Field(default_factory=list)
    upstream: Upstream = Field(default_factory=Upstream)
    outputs: dict[str, dict] = Field(default_factory=dict)
    result: dict | None = None
    submit: dict | None = None
    render: dict | None = None
    shared_rules: list[str] = Field(default_factory=list)
    on_enter: dict[str, Any] | None = None


# The spec runtime facade imports Spec. Resolve its form type after Spec exists.
from harness.tools.shared.spec_runtime.forms import DeliveryForm  # noqa: E402

Spec.model_rebuild()
InjectWhen.model_rebuild()


class Deliver(_Strict):
    submit: Literal["artifact", "verdict"]
    spec: str | None = None
    max_nudges: int = Field(default=DEFAULT_MAX_NUDGES, ge=0)
    max_turns: int = Field(default=DEFAULT_MAX_TURNS, ge=1)
    timeout_min: float = Field(default=DEFAULT_TIMEOUT_MIN, gt=0)
    max_rejections: int = Field(default=DEFAULT_MAX_REJECTIONS, ge=1)


class AgentDef(_Strict):
    title: str = ""
    prompt: str
    access: Access = Field(default_factory=Access)
    deliver: Deliver | None = None  # None = assistant (in-flow, no submit)
    spec: str | dict[str, Any] | None = None


class PromptItem(_Strict):
    id: str
    text: str


class Rule(_Strict):
    id: str = ""
    title: str
    description: str = ""
    enabled: bool = True
    order: int = 100
    applies_to: list[Literal["executor", "assistant", "reviewer"]] | None = None  # Node.role(); deliver.submit artifact/verdict/assistant
    # inject_when gate (orthogonal to applies_to / role()):
    #   writer  → access.write.produces ∧ is_primary（薄档写+交卷文案）
    #   primary → is_primary ∧ ¬access.write.produces（主交卷不写产物，如 03 orch）
    #   verdict → kind == verdict
    inject_when: Literal["primary", "writer", "verdict"] | InjectWhen | None = None
    prompt: str = ""
    prompt_items: list[PromptItem] = Field(default_factory=list)
    _source_path: str = PrivateAttr(default="")

    @model_validator(mode="after")
    def _prompt_source(self) -> "Rule":
        if not self.prompt_items and not (self.prompt or "").strip():
            raise ValueError("rule needs 'prompt' or 'prompt_items'")
        return self


class UsageRule(Rule):
    audience: Literal["bound", "observer", "all"] = "bound"


class SpecFile(_Strict):
    description: str
    schema_: dict | None = Field(default=None, alias="schema")
    checks: list[dict] = Field(default_factory=list)
    upstream: Upstream = Field(default_factory=Upstream)


# {{var}} values come from config.toml (Q4): template variable -> flat key. A missing key fails at load.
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
    out["submit_tool"] = layout.submit_tool()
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
    """Delayed rendering for package prompt/usage only (§3.4)."""

    def sub(match: re.Match) -> str:
        name = match.group(1)
        if name not in variables:
            raise ConfigError(f"{source}: undefined package variable {{{{{name}}}}}")
        return variables[name]

    return _PKG_VAR.sub(sub, text)


def package_template_vars(node: Node) -> dict[str, str]:
    out = dict(template_vars())
    out["node_id"] = node.id
    for prod in node.produces:
        slot = (prod.output or "main").strip() or "main"
        out[f"outputs.{slot}"] = prod.path
    return out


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


def _normalize_agents(data: dict, path: Path) -> dict[str, "AgentDef"]:
    """I-50: ``executor: executor`` (template name), ``{agent: <name>, ...overrides}`` or an inline agent object.

    Returns the inline definitions by agent key.
    """
    inline_defs: dict[str, AgentDef] = {}
    agents = data.get("agents")
    if not isinstance(agents, dict):
        return inline_defs
    for key, value in list(agents.items()):
        if isinstance(value, str):
            agents[key] = {"agent": value}
        elif isinstance(value, dict) and "agent" not in value:
            # inline agent: the template fields (prompt / access / deliver / title) live right here
            where = _line_of(path, rf'^\s*{key}:')
            if "prompt" not in value:
                raise ConfigError(f"{where}: inline agent {key!r} needs 'prompt' "
                                  f"(omit deliver for assistant; or give a template name: `{key}: executor`)")
            tpl = {k: value[k] for k in ("title", "prompt", "access", "deliver", "spec") if k in value}
            try:
                definition = AgentDef.model_validate(tpl)
            except ValueError as exc:
                raise ConfigError(f"{where}: inline agent {key!r}: {exc}") from exc
            definition.prompt = render(definition.prompt, path)
            rest = {k: v for k, v in value.items() if k not in tpl}
            rest["agent"] = ""
            agents[key] = rest
            inline_defs[key] = definition
    return inline_defs


def _resolve_agents(root: Path, node: Node, path: Path, inline_defs: dict[str, "AgentDef"]) -> None:
    for key, agent in node.agents.items():
        if key in inline_defs:
            agent._definition = inline_defs[key]
            continue
        if not agent.agent:
            raise ConfigError(f"{_line_of(path, rf'^\s*{key}:')}: agent {key!r} needs a template name")
        try:
            agent._definition = load_agent_def(root, agent.agent)
        except ConfigError as exc:
            # Prefer node-YAML line for short-name misses (compat with prior error shape).
            if _is_path_ref(agent.agent):
                raise
            known = sorted(p.stem for p in (root / layout.AGENTS).glob("*.yaml"))
            raise ConfigError(
                f"{_line_of(path, rf'^\s*{key}:')}: unknown agent {agent.agent!r} "
                f"(no {(root / layout.AGENTS / f'{agent.agent}.yaml').relative_to(root)}; "
                f"known: {', '.join(known) or 'none'})"
            ) from exc


def _build_node(root: Path, data: dict, path: Path) -> Node:
    if "rev" in data:
        raise ConfigError(f"{_line_of(path, r'^\s*rev:')}: rev is host-set (queue), not a YAML key")
    inline_defs = _normalize_agents(data, path)
    if isinstance(data.get("agents"), dict):
        agents = data["agents"]
        flow_in = data.get("flow")
        if flow_in is None:
            data = {**data, "flow": default_flow(agents)}
        elif isinstance(flow_in, dict) and not flow_in.get("edges"):
            data = {**data, "flow": {**default_flow(agents), **flow_in}}
    try:
        node = Node.model_validate(data)
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    _resolve_agents(root, node, path, inline_defs)
    from harness.tools.mcp.config import load_v5_contract

    for agent in node.agents.values():
        for name in set(agent.tools.mcp) | agent.tools.mcp_allow.keys():
            contract_path = root / layout.TOOLS_MCP / name / "v5.yaml"
            if contract_path.is_file():
                contract = load_v5_contract(contract_path)
                if set(contract.lifecycle_tools).intersection(agent.tools.mcp_allow.get(name, [])):
                    raise ConfigError(f"{path}: mcp_allow includes a lifecycle tool for {name}")
    validate_flow(node, path, root)
    for produce in node.produces:
        if not produce.spec:
            artifact = next(n for n, a in node.agents.items() if node.kind(n) == "artifact")
            deliver = node.agents[artifact].definition.deliver
            default = deliver.spec if deliver else None
            if not default:
                raise ConfigError(
                    f"{path}: produces {produce.path!r} has no spec and the artifact agent has no deliver.spec"
                )
            produce.spec = default
    return node


def _is_path_ref(name: str) -> bool:
    """Repo-root-relative path ref (contains ``/`` or starts with ``.``)."""
    return "/" in name or name.startswith(".")


def _resolve_repo_rel(root: Path, name: str, kind: str) -> Path:
    """Resolve a repo-root-relative path to an existing ``.yaml`` (optional suffix).

    Short ids are rejected. Absolute paths and ``..`` are rejected.
    """
    if not _is_path_ref(name):
        raise ConfigError(
            f"{kind} {name!r}: use a repo-root-relative path "
            f"(e.g. harness/specs/{name}.yaml), not a short name"
        )
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts:
        raise ConfigError(f"{kind} {name!r}: path must stay under the repo root")
    candidates = [root / rel]
    if not str(name).endswith(".yaml"):
        candidates.append(root / f"{name}.yaml")
    for path in candidates:
        if path.is_file():
            return path
    raise ConfigError(f"{kind} {name!r}: missing {root / name}")


def resolve_orchestration(root: Path, name: str) -> Path:
    """Orch by API stem (scan product + ``.benchmark`` orch dirs) or by repo-relative path."""
    if _is_path_ref(name):
        return _resolve_repo_rel(root, name, "orchestration")
    for base in layout.orch_dirs():
        path = root / base / f"{name}.yaml"
        if path.is_file():
            return path
    searched = ", ".join(str(d / f"{name}.yaml") for d in layout.orch_dirs())
    raise ConfigError(f"orchestration {name!r}: not found (looked in {searched})")


def resolve_node_path(root: Path, node_id: str) -> Path:
    return _resolve_repo_rel(root, node_id, "node")


def resolve_spec_path(root: Path, spec_id: str) -> Path:
    if not _is_path_ref(spec_id):
        raise ConfigError(
            f"spec {spec_id!r}: use a repo-root-relative path (e.g. harness/specs/foo.yaml), not a short name"
        )
    from harness.tools.shared.spec_runtime.package import resolve_package_dir

    pkg = resolve_package_dir(root, spec_id)
    if pkg is not None:
        return pkg / "spec.yaml"
    return _resolve_repo_rel(root, spec_id, "spec")


def _legacy_spec(spec_id: str, path: Path, root: Path, raw: SpecFile) -> Spec:
    short = path.stem
    rel = path.relative_to(root).as_posix()
    checks = [{**c, "severity": c.get("severity", "block")} if isinstance(c, dict) else c for c in raw.checks]
    schema = raw.schema_
    outputs: dict[str, dict] = {"main": {"role": "authority"}}
    if schema is not None:
        outputs["main"]["schema"] = rel
    return Spec(
        id=short,
        path=rel,
        format="legacy",
        version="0.0.0-legacy",
        form="workspace",
        prompt=render(raw.description, path),
        prompt_template=raw.description,
        schema_=schema,
        checks=checks,
        upstream=raw.upstream,
        outputs=outputs,
    )


def validate_spec_bindings(root: Path, node: Node, node_path: Path) -> None:
    """I6: writer produces spec match; non-writers cannot bind workspace delivery."""
    for agent in node.agents:
        bound = node.spec_binding(root, agent)
        if node.is_writer(agent):
            prod_specs = {load_spec(root, p.spec).id for p in node.produces if p.spec}
            if bound.form == "workspace" and bound.id not in prod_specs and prod_specs:
                raise ConfigError(
                    f"{node_path}: produces_spec_mismatch for writer {agent!r}: "
                    f"bound {bound.id!r} vs produces {sorted(prod_specs)}"
                )
        elif bound.form == "workspace":
            raise ConfigError(f"{node_path}: workspace_spec_without_write: agent {agent!r} bound {bound.id!r}")
        explicit = node.agents[agent].spec
        if isinstance(explicit, dict) and explicit.get("from") == "produces" and not node.is_writer(agent):
            raise ConfigError(f"{node_path}: from_produces_non_writer: agent {agent!r}")


def validate_produces_slots(root: Path, node: Node, node_path: Path) -> None:
    """Package specs: produces[].output must cover every delivery.outputs slot."""
    by_spec: dict[str, set[str]] = {}
    for prod in node.produces:
        if not prod.spec:
            continue
        spec = load_spec(root, prod.spec)
        if spec.format != "package":
            continue
        slot = (prod.output or "").strip()
        if not slot:
            raise ConfigError(
                f"{node_path}: produce {prod.path!r} needs output slot for package spec {spec.id!r}"
            )
        by_spec.setdefault(spec.id, set()).add(slot)
    for prod in node.produces:
        if not prod.spec:
            continue
        spec = load_spec(root, prod.spec)
        if spec.format != "package":
            continue
        needed = set(spec.outputs.keys())
        have = by_spec.get(spec.id, set())
        if have != needed:
            raise ConfigError(
                f"{node_path}: produces_slots_incomplete for spec {spec.id!r}: "
                f"need {sorted(needed)}, have {sorted(have)}"
            )


def bound_spec_for_agent(node: Node, agent: str, specs: dict[str, Spec]) -> Spec | None:
    """P2 hook: writers bind their produces spec; observers bind None (§3.4)."""
    if not node.is_writer(agent):
        return None
    for prod in node.produces:
        spec = specs.get(prod.spec)
        if spec is not None:
            return spec
    return None


def load_node(root: Path, node_id: str) -> Node:
    path = resolve_node_path(root, node_id)
    data = _load_yaml(path)
    short = path.stem
    data.setdefault("id", short)
    if data["id"] != short:
        raise ConfigError(f"{path}: id {data['id']!r} != file name {short!r}")
    node = _build_node(root, data, path)
    validate_produces_slots(root, node, path)
    validate_spec_bindings(root, node, path)
    return node


def load_workflow(root: Path, name: str) -> tuple[Workflow, list[Node]]:
    path = resolve_orchestration(root, name)
    data = _load_yaml(path)
    short = path.stem
    data.setdefault("id", short)
    # I-50: `nodes:` mixes repo-relative node paths and inline node objects (need an `id`).
    inline_objs: dict[int, dict] = {}
    path_refs: dict[int, str] = {}
    if isinstance(data.get("nodes"), list):
        ids = []
        for i, item in enumerate(data["nodes"]):
            if isinstance(item, dict):
                if not isinstance(item.get("id"), str) or not item["id"]:
                    raise ConfigError(f"{_line_of(path, r'^\s*nodes:')}: inline node #{i + 1} needs an 'id'")
                inline_objs[i] = dict(item)
                ids.append(item["id"])
            elif isinstance(item, str):
                try:
                    node_path = resolve_node_path(root, item)
                except ConfigError as exc:
                    raise ConfigError(
                        f"{_line_of(path, re.escape(item))}: unknown node {item!r} ({exc})"
                    ) from exc
                path_refs[i] = item
                ids.append(node_path.stem)  # runtime id = file stem
            else:
                raise ConfigError(f"{path}: nodes[{i}] must be a repo-relative node path or an inline node object")
        data = {**data, "nodes": ids}
    try:
        workflow = Workflow.model_validate(data)
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    nodes: list[Node] = []
    for i, _node_id in enumerate(workflow.nodes):
        if i in inline_objs:
            built = _build_node(root, inline_objs[i], path)
            validate_produces_slots(root, built, path)
            validate_spec_bindings(root, built, path)
            nodes.append(built)
        else:
            nodes.append(load_node(root, path_refs[i]))
    for node in nodes:
        for produce in node.produces:
            load_spec(root, produce.spec)
    return workflow, nodes


def list_workflows(root: Path) -> list[str]:
    """Orch file stems from product and ``.benchmark`` orch dirs (union by stem)."""
    found: dict[str, None] = {}
    for base in layout.orch_dirs():
        folder = root / base
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError:
                continue
            if isinstance(data, dict) and isinstance(data.get("nodes"), list):
                found[path.stem] = None
    return sorted(found)


def _validate(model, data: dict, path: Path):
    try:
        return model.model_validate(data)
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def load_spec(root: Path, spec_id: str) -> Spec:
    from harness.tools.shared.spec_runtime.package import load_spec_package, resolve_package_dir

    pkg_dir = resolve_package_dir(root, spec_id)
    if pkg_dir is not None:
        return load_spec_package(root, pkg_dir)
    path = resolve_spec_path(root, spec_id)
    raw = _validate(SpecFile, _load_yaml(path), path)
    return _legacy_spec(spec_id, path, root, raw)


def load_agent_def(root: Path, name: str) -> AgentDef:
    """Load agent template by short name or repo-root-relative path.

    Short name → ``harness/workflows/agents/<name>.yaml``.
    Path ref (contains ``/`` or starts with ``.``) → that ``.yaml`` under the repo
    (used by ``.benchmark/.../agents/`` dedicated extract agents).
    """
    if _is_path_ref(name):
        path = _resolve_repo_rel(root, name, "agent")
    else:
        path = root / layout.AGENTS / f"{name}.yaml"
        if not path.is_file():
            raise ConfigError(f"agent {name!r}: missing {path.relative_to(root)}")
    agent_def = _validate(AgentDef, _load_yaml(path), path)
    agent_def.prompt = render(agent_def.prompt, path)
    return agent_def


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


def parse_usage_rules(raw_yaml: str, *, spec_id: str, source: Path | str,
                      variables: dict[str, str] | None = None) -> list[UsageRule]:
    try:
        data = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{source}: invalid usage YAML: {exc}") from exc
    if isinstance(data, dict) and set(data) == {"id", "title", "items"} and data["items"] == []:
        return []
    if not isinstance(data, list):
        raise ConfigError(f"{source}: usage must be a list of rules")
    rules = []
    for entry in data:
        rule = _validate(UsageRule, entry, Path(source))
        if not rule.id.strip() or any(not item.text.strip() for item in rule.prompt_items):
            raise ConfigError(f"{source}: usage rule needs a nonempty id and text")
        rule.id = f"spec:{spec_id}/{rule.id}"
        if variables is not None:
            for item in rule.prompt_items:
                item.text = render_package_text(item.text, source, variables)
            rule.prompt = render_package_text(rule.prompt, source, variables)
            rule.prompt = assemble_rule_prompt(rule)
        rules.append(rule)
    return sorted(rules, key=lambda rule: (rule.order, rule.id))


def assemble_rule_prompt(rule: Rule, *, skip_item_ids: set[str] | None = None) -> str:
    skip = skip_item_ids or set()
    if rule.prompt_items:
        lines = [
            f"- {item.text.strip()}"
            for item in rule.prompt_items
            if item.id not in skip
        ]
        return "\n".join(lines)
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


def merged_rules_policy(node: Node, agent: str) -> tuple[set[str], dict[str, set[str]]]:
    ag = node.agents[agent]
    skip_files = {e.strip() for e in node.rules_skip + ag.rules_skip if e.strip()}
    trim: dict[str, set[str]] = {}
    for src, ids in {**node.rules_trim, **ag.rules_trim}.items():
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


def _spec_outcome_flags(spec: Spec) -> set[str]:
    flags: set[str] = set()
    if spec.form == "workspace":
        flags.add("delivers")
    for oc in ((spec.submit or {}).get("outcomes") or {}).values():
        if not isinstance(oc, dict):
            continue
        if oc.get("escape"):
            flags.add("escape")
        if oc.get("review"):
            flags.add("review")
        if oc.get("redo_request"):
            flags.add("redo_request")
        if oc.get("forward"):
            flags.add("forward")
    return flags


def inject_when_matches(
    node: Node,
    agent: str,
    gate: Literal["primary", "writer", "verdict"] | InjectWhen | None,
    *,
    bound: Spec | None = None,
) -> bool:
    """Match Rule.inject_when against deliver.submit + access.write.produces (via Node.is_writer / is_primary)."""
    if gate is None:
        return True
    if isinstance(gate, InjectWhen):
        if gate.is_writer is not None and gate.is_writer != node.is_writer(agent):
            return False
        if gate.spec and (bound is None or bound.id != gate.spec):
            return False
        if gate.delivery_form and (bound is None or bound.form != gate.delivery_form):
            return False
        if gate.outcome_flag and (
            bound is None or gate.outcome_flag not in _spec_outcome_flags(bound)
        ):
            return False
        if gate.outcome_enabled and bound is not None:
            outcomes = set((bound.submit or {}).get("outcomes") or {})
            if not set(gate.outcome_enabled) <= outcomes:
                return False
        if gate.node_rev_gt is not None and node.rev <= gate.node_rev_gt:
            return False
        return True
    if gate == "writer":
        return node.is_writer(agent) and node.is_primary(agent)
    if gate == "primary":
        return node.is_primary(agent) and not node.is_writer(agent)
    if gate == "verdict":
        return node.kind(agent) == "verdict"
    return False


def agent_bound_spec(root: Path, node: Node, agent: str, specs: dict[str, Spec] | None = None) -> Spec | None:
    """Resolve the agent's declared (or inferred) binding for injection."""
    from backend.workflow.legacy_binding_adapter import resolve_spec_ref

    try:
        path = resolve_spec_ref(node, agent, node.spec_binding_ref(agent), root=root)
        if specs and path in specs:
            return specs[path]
        return load_spec(root, path)
    except ConfigError:
        return bound_spec_for_agent(node, agent, specs) if specs else None


def load_global_rules(
    root: Path,
    role: str | None = None,
    *,
    node: Node | None = None,
    agent: str | None = None,
    specs: dict[str, Spec] | None = None,
) -> list[Rule]:
    """Load global rules.

    Preferred: ``load_global_rules(root, node=node, agent=agent)`` — filters by
    ``applies_to`` (via ``node.role(agent)``) **and** ``inject_when`` gates (primary / writer / verdict).

    Legacy/tests: ``load_global_rules(root, role)`` — ``applies_to`` only; rules with
    ``inject_when`` set are skipped (need a live agent instance to evaluate).
    """
    folder = root / layout.RULES_GLOBAL
    rules = [load_rule(root, str(p.relative_to(root / "harness"))) for p in sorted(folder.glob("*.yaml"))]
    rules = [r for r in rules if r.enabled]
    if node is not None and agent is not None:
        role = node.role(agent)
        rules = [r for r in rules if r.applies_to is None or role in r.applies_to]
        bound = agent_bound_spec(root, node, agent, specs)
        rules = [r for r in rules if inject_when_matches(node, agent, r.inject_when, bound=bound)]
    elif role is not None:
        rules = [r for r in rules if r.applies_to is None or role in r.applies_to]
        rules = [r for r in rules if r.inject_when is None]
    return sorted(rules, key=lambda r: (r.order, r.id))
