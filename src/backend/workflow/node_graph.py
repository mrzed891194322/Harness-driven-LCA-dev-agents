"""Inner graph (harness-arch-v6 §4.4, §5.5, D20): one LangGraph StateGraph per queue item, star topology.

Graph nodes = the orchestrator + each sub-agent of ``node.yaml``; each graph node = one agent turn:
build prompt -> write the turn's control context -> ``driver.run_turn`` (pi session) -> host re-reads the
accepted envelope -> route. Routing:

* orchestrator ``send(to=X)``  -> X;  sub-agent ``send`` -> orchestrator (D7);
* orchestrator ``deliver``: ``submit`` -> product gate (I1) -> ``passed`` or ``<check_failure>`` back to the
  orchestrator (counts ``budget.max_check_retries``); ``blocked`` / ``failed`` end the node; ``redo_upstream``
  returns to the outer queue (D10, I7).

Budget counters (``budget.max_dispatches`` / ``max_rework`` / ``max_check_retries``) replace the old flow
back-edge counts; exhausted -> ``budget.on_exhausted``. ``recursion_limit`` / ``same_tool_limit`` stay as
fuses. Transport or model errors without a submit and without ``abort_reason`` are retried once by the
graph (RetryPolicy ``max_attempts=2``). No checkpointer: a stopped or crashed node reruns whole.
Soft review audit (§6.2, D4): ``submit_without_review`` / ``submit_after_rework_unreviewed`` are warn
events only.
"""
from __future__ import annotations

import hashlib
import json
import operator
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.types import RetryPolicy

from backend.workflow import layout, messages
from backend.workflow.access import system_tools
from backend.workflow.config import DEFAULT_MAX_TURNS, Node
from backend.workflow.events import EventLog
from backend.workflow.host_blocks import (
    KIND_CHECK_FAILURE,
    KIND_MESSAGE,
    HostBlockStore,
)
from backend.workflow.inject import (
    injection_event_payload,
    read_feedback,
    write_session_injection_doc,
)
from backend.workflow.node_exits import terminal_outcome
from backend.workflow.turn import AgentDriver, PromptBuilder, TurnRequest
from harness.tools.harness_control.control import (
    PROTOCOL,
    accepted_record,
    tool_descriptors,
    tools_hash,
)
from harness.tools.shared.spec_runtime.api import GateResult
from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.package import load_message_package


class TransientTurnError(RuntimeError):
    """Turn ended with a transport/model error and no submit: retried by RetryPolicy."""


class NodeStopped(RuntimeError):
    pass


class NodeFatal(RuntimeError):
    pass


class NodeState(TypedDict, total=False):
    node: str
    rev: int
    step: int
    attempts: dict[str, int]
    history: Annotated[list[dict], operator.add]
    seq: int  # messages so far
    log: list[dict]  # compact message log (node_status / audit)
    host_blocks: list[dict]
    grants: dict[str, list[str]]  # receiver -> workspace-relative paths granted by messages (D12)
    counters: dict[str, int]  # dispatches / rework / check_retries
    audit: list[dict]
    next: str
    outcome: dict | None


@dataclass
class NodeOutcome:
    kind: str  # passed | failed | blocked | redo_upstream | stopped
    reason: str = ""
    redo: dict | None = None
    steps: int = 0
    attempts: dict[str, int] = field(default_factory=dict)
    fatal: bool = False
    code: str = ""
    audit: list[dict] = field(default_factory=list)


@dataclass
class NodeContext:
    workspace: Path
    run_id: str
    driver: AgentDriver
    prompt_builder: PromptBuilder
    events: EventLog  # bound to node / rev
    gate: Callable[[Node], GateResult]  # product gate on deliver exit=submit
    stop_requested: Callable[[], bool] = lambda: False
    redo_targets: dict[str, list[str]] = field(default_factory=dict)  # {earlier node: [slot paths]}
    redo: dict | None = None  # why this queue item exists (redo segment)
    inputs: dict[str, Path | None] = field(default_factory=dict)  # spec inputs resolved by the runner
    redos_used: int = 0
    max_redos: int = 0
    retry_interval: float = 2.0
    repo_root: Path | None = None


def write_control_context(root: Path, node: Node, agent: str, attempt: int, storage: Path, *, workspace: Path,
                          inputs: dict[str, Path | None] | None = None, redo_targets=(),
                          node_status: dict | None = None, message_schema: dict | None = None) -> Path:
    """Host-owned per-turn ``control_context.json`` (protocol 4) the ``harness_control`` server re-reads per call."""
    ws, art = workspace, workspace / "artifacts"
    schema = message_schema if message_schema is not None else load_message_package(root).schema
    visible = system_tools(root, node, agent)
    doc = {
        "protocol": PROTOCOL, "workflow": node.workflow, "node_id": node.id, "run_path": node.run_path,
        "rev": node.rev, "agent": agent, "kind": node.kind(agent), "round": attempt,
        "orchestrator": node.orchestrator, "agents": {a: node.kind(a) for a in node.all_agents},
        "for_spec": node.produces.spec,
        "receiver_writes": {a: [_rel(ws, art / p) for p in node.writes_paths(a)] for a in node.all_agents},
        "slot_paths": {s: str(art / p) for s, p in node.produces.slots.items()},
        "own_slots": list(node.agent(agent).writes) if node.is_writer(agent) else [],
        "inputs": {s: (str(p) if p else None) for s, p in (inputs or {}).items()},
        "workspace": str(ws.absolute()), "visible_tools": visible,
        "tools_hash": tools_hash(tool_descriptors(schema, visible)),
        "redo_targets": sorted(redo_targets),
    }
    if node_status is not None:
        doc["node_status"] = node_status
    storage.mkdir(parents=True, exist_ok=True)
    path = storage / "control_context.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _rel(ws: Path, path: Path) -> str:
    return path.relative_to(ws).as_posix() if path.is_relative_to(ws) else str(path)


class NodeGraph:
    def __init__(self, node: Node, ctx: NodeContext) -> None:
        self.node, self.ctx = node, ctx
        self.root = self._repo_root()
        self.message_spec = load_message_package(self.root)
        graph = StateGraph(NodeState)
        retry = RetryPolicy(max_attempts=2, initial_interval=ctx.retry_interval, jitter=False,
                            retry_on=TransientTurnError)
        agents = node.all_agents
        for agent in agents:
            graph.add_node(agent, self._agent_fn(agent), retry_policy=retry)
        # Star edges: orchestrator -> any sub-agent or END; each sub-agent -> orchestrator (or END on a host stop).
        graph.add_conditional_edges(node.orchestrator, self._route, {**{a: a for a in agents}, END: END})
        for agent in node.agents:
            graph.add_conditional_edges(agent, self._route, {node.orchestrator: node.orchestrator, END: END})
        graph.set_entry_point(node.orchestrator)
        self.graph = graph.compile()

    @staticmethod
    def _route(state: NodeState) -> str:
        return END if state.get("outcome") else state["next"]

    def _repo_root(self) -> Path:
        if self.ctx.repo_root is not None:
            return Path(self.ctx.repo_root)
        root = getattr(self.ctx.prompt_builder, "root", None)
        if root is not None:
            return Path(root)
        raise ValueError("missing host repository root")

    def _storage(self, session_key: str) -> Path:
        storage = self.ctx.workspace / "tmp" / "pi-workflow" / self.ctx.run_id / session_key.replace("/", "__")
        storage.mkdir(parents=True, exist_ok=True)
        return storage

    # ---------- node_status (§5.6) ----------
    def node_status(self, state: NodeState) -> dict[str, Any]:
        b, c = self.node.budget, dict(state.get("counters") or {})
        log = list(state.get("log") or [])
        rework: dict[str, int] = {}
        last_verdict = None
        for m in log:
            v = m.get("verdict")
            if m.get("intent") == "review" and isinstance(v, dict):
                last_verdict = {"seq": m["seq"], "from": m["from"], **v,
                                "reviewed_digest": m.get("reviewed_digest", "")}
                if v.get("decision") == "rework" and v.get("target"):
                    rework[v["target"]] = rework.get(v["target"], 0) + 1

        def row(used: int, cap: int) -> dict[str, int]:
            return {"used": used, "max": cap, "left": max(cap - used, 0)}

        return {
            "node": self.node.run_path, "rev": self.node.rev,
            "dispatches": [{"seq": m["seq"], "to": m["to"], "intent": m["intent"], "round": m.get("round")}
                           for m in log if m["from"] == self.node.orchestrator],
            "messages": [{"seq": m["seq"], "from": m["from"], "to": m["to"], "intent": m["intent"]} for m in log],
            "rework": rework,
            "last_verdict": last_verdict,
            "budget": {
                "max_dispatches": row(c.get("dispatches", 0), b.max_dispatches),
                "max_rework": row(c.get("rework", 0), b.max_rework),
                "max_check_retries": row(c.get("check_retries", 0), b.max_check_retries),
                "max_redos": row(self.ctx.redos_used, self.ctx.max_redos),
            },
        }

    # ---------- control context (one per turn) ----------
    def _control_context(self, state: NodeState, agent: str, attempt: int, storage: Path) -> Path:
        status = self.node_status(state) if self.node.kind(agent) == "orchestrator" else None
        return write_control_context(self.root, self.node, agent, attempt, storage, workspace=self.ctx.workspace,
                                     inputs=self.ctx.inputs, redo_targets=self.ctx.redo_targets,
                                     node_status=status, message_schema=self.message_spec.schema)

    def _read_envelope(self, result, req: TurnRequest, context_path: Path) -> dict[str, Any]:
        paths = [Path(p) for p in (getattr(result, "submit_path", None),) if p]
        if not paths or not paths[0].is_file():
            raise ValueError("submit_unreadable")
        raw = paths[0].read_bytes()
        record = accepted_record(context_path, req.attempt)
        if not record.is_file() or hashlib.sha256(record.read_bytes()).digest() != hashlib.sha256(raw).digest():
            raise ValueError("submit differs from the accepted envelope")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or data.get("tool") not in ("send", "deliver"):
            raise ValueError("submit_unreadable: not an envelope")
        if data.get("from") != req.agent:
            raise ValueError("envelope sender mismatch")
        return data

    def _exhausted(self, which: str) -> dict:
        kind = self.node.budget.on_exhausted
        return {"kind": kind, "reason": f"budget_exhausted: {which}", "code": "budget_exhausted"}

    # ---------- one agent turn ----------
    def _agent_fn(self, agent: str):
        node, ctx = self.node, self.ctx
        is_orch = agent == node.orchestrator

        def fn(state: NodeState) -> dict:
            if ctx.stop_requested():
                raise NodeStopped(f"{node.run_path} 被用户停止")
            blocks = HostBlockStore.from_state(state.get("host_blocks"))
            attempts = dict(state.get("attempts") or {})
            step = int(state.get("step") or 0) + 1
            attempt = attempts.get(agent, 0) + 1
            inbound = blocks.take(agent)
            message = next((b for b in reversed(inbound) if b.kind == KIND_MESSAGE), None)
            failure = next((b for b in reversed(inbound) if b.kind == KIND_CHECK_FAILURE), None)
            msg_rec = json.loads((ctx.workspace / message.payload_ref).read_text(encoding="utf-8")) if message else None
            context = {
                "redo": ctx.redo, "redo_targets": ctx.redo_targets, "message": msg_rec,
                "check_failure": read_feedback(ctx.workspace / failure.payload_ref) if failure else None,
                "inputs": ctx.inputs,
            }
            prompt = ctx.prompt_builder(node, agent, attempt, None, {}, context)
            session_key = f"{node.run_path}.{agent}"
            grants = list((state.get("grants") or {}).get(agent) or [])
            req = TurnRequest(node=node, agent=agent, attempt=attempt, prompt=prompt, workspace=ctx.workspace,
                              run_id=ctx.run_id, session_key=session_key, resume=attempt > 1, step=step,
                              extra={"message_grants": grants})
            system_fn = getattr(ctx.prompt_builder, "system", None)
            if system_fn is not None:
                req.extra["system"] = system_fn(node, agent)
            ev = ctx.events.bind(agent=agent, attempt=attempt, step=step)
            self._emit_injection(ev, node, agent, attempt, prompt)
            storage = self._storage(session_key)
            context_path = self._control_context(state, agent, attempt, storage)
            req.extra["control_context_path"] = str(context_path)
            req.extra["storage_dir"] = str(storage)
            ev.emit("turn_start", model=node.agent(agent).model, resume=req.resume)
            render_events = storage / "render_events.jsonl"
            render_offset = render_events.stat().st_size if render_events.is_file() else 0
            result = ctx.driver.run_turn(req)
            if render_events.is_file():
                with render_events.open("rb") as records:
                    records.seek(render_offset)
                    for line in records:
                        record = json.loads(line)
                        ev.emit("render", **{k: record[k] for k in ("slot", "renderer", "renderer_sha256", "path")})
            ev.emit("turn_end", submitted=result.submit is not None, abort_reason=result.abort_reason,
                    error=result.error[:500], aborted=result.aborted, nudges=result.nudges)
            if result.fatal:
                raise NodeFatal(f"{node.run_path} 致命错误：{result.error}")
            base = {"attempts": {**attempts, agent: attempt}, "step": step, "host_blocks": blocks.to_state()}
            if result.submit is None:
                if ctx.stop_requested():
                    raise NodeStopped(f"{node.run_path} 被用户停止（{agent} 第 {attempt} 轮中断）")
                if result.error and not result.abort_reason and not result.aborted:
                    raise TransientTurnError(result.error)
                why = result.abort_reason or ("aborted" if result.aborted else "no_submit")
                detail = f"no_submit: {agent} 未成功提交（{why}）" + (f"：{result.error}" if result.error else "")
                return {**base, "outcome": {"kind": "failed", "reason": detail, "code": why}}
            try:
                env = self._read_envelope(result, req, context_path)
            except (ValueError, OSError) as exc:
                ev.emit("submit_rejected", errors=[str(exc)], by="host")
                return {**base, "outcome": {"kind": "failed", "reason": f"submit_invalid: {exc}",
                                            "code": "submit_unreadable"}}
            if env["tool"] == "send":
                return {**base, **self._on_send(state, agent, env, blocks, ev)}
            if not is_orch:
                return {**base, "outcome": {"kind": "failed", "reason": "deliver from a sub-agent",
                                            "code": "submit_unreadable"}}
            return {**base, **self._on_deliver(state, agent, attempt, env["deliver"], blocks, ev)}

        return fn

    def _emit_injection(self, ev, node: Node, agent: str, attempt: int, prompt: str) -> None:
        build = getattr(self.ctx.prompt_builder, "build_session_injection_report", None)
        if not callable(build):
            return
        try:
            report = build(node, agent, attempt=attempt, user_prompt=prompt, run_id=self.ctx.run_id)
            dest = write_session_injection_doc(self.root, report, workspace=self.ctx.workspace)
            session_doc = next((dest.relative_to(b).as_posix() for b in (self.ctx.workspace.parent, self.root,
                                self.ctx.workspace) if dest.is_relative_to(b)), str(dest))
            ev.emit("injection", **injection_event_payload(report, session_doc=session_doc))
        except Exception as exc:  # noqa: BLE001
            ev.emit("injection", schema="harness.injection.session/2", ok=False, planned={},
                    actual={"ok": False, "failed": [{"path": "(session_injection)", "error": str(exc)[:300]}]},
                    sections={}, session_doc="")

    def _digest(self) -> str:
        art = self.ctx.workspace / "artifacts"
        return outputs_digest({s: art / p for s, p in self.node.produces.slots.items()}, art)

    def _on_send(self, state: NodeState, agent: str, env: dict, blocks: HostBlockStore, ev) -> dict:
        node, ws = self.node, self.ctx.workspace
        msg = env["message"]
        seq = int(state.get("seq") or 0) + 1
        is_review = msg.get("intent") == "review"
        rec = messages.record(ws, node.run_path, seq, env, reviewed_digest=self._digest() if is_review else "")
        ev.emit("message_sent", seq=seq, frm=agent, to=msg["to"], intent=msg["intent"], path=rec["path"],
                files=[f["path"] for f in rec["files"]],
                **({"decision": msg["verdict"].get("decision")} if is_review else {}))
        counters = dict(state.get("counters") or {})
        log = [*(state.get("log") or []), {k: rec.get(k) for k in ("seq", "from", "to", "intent", "round", "verdict",
                                                                   "reviewed_digest") if k in rec}]
        out: dict[str, Any] = {"seq": seq, "log": log, "counters": counters,
                               "history": [{"seq": seq, "from": agent, "to": msg["to"], "intent": msg["intent"]}]}
        if agent == node.orchestrator:
            counters["dispatches"] = counters.get("dispatches", 0) + 1
            if counters["dispatches"] > node.budget.max_dispatches:
                out["outcome"] = self._exhausted("max_dispatches")
                return out
        if is_review and (msg.get("verdict") or {}).get("decision") == "rework":
            counters["rework"] = counters.get("rework", 0) + 1
            if counters["rework"] > node.budget.max_rework:
                out["outcome"] = self._exhausted("max_rework")
                return out
        to = msg["to"] if agent == node.orchestrator else node.orchestrator
        grants = {k: list(v) for k, v in (state.get("grants") or {}).items()}
        grants.setdefault(to, [])
        grants[to].extend(f["path"] for f in rec["files"] if f["path"] not in grants[to])
        out["grants"] = grants
        blocks.open(KIND_MESSAGE, target_agent=to, node_run_key=node.run_path, round=seq, payload_ref=rec["path"])
        out["host_blocks"] = blocks.to_state()
        out["next"] = to
        return out

    def _on_deliver(self, state: NodeState, agent: str, attempt: int, payload: dict, blocks: HostBlockStore,
                    ev) -> dict:
        node, ws = self.node, self.ctx.workspace
        ev.emit("deliver", exit=payload.get("exit"),
                **{k: str(payload[k])[:500] for k in ("summary", "reason", "target_node") if payload.get(k)})
        if payload.get("exit") != "submit":
            outcome = terminal_outcome(payload)
            if outcome["kind"] == "redo_upstream":
                outcome["redo"]["requested_by"] = node.run_key
            return {"outcome": outcome}
        gate = self.ctx.gate(node)
        blocking = [f for f in gate.items if f.severity in ("block", None)]
        for f in gate.items:
            if f.severity == "warn":
                ev.emit("check_warn", code=f.code, msg=f.msg[:500])
        if blocking:
            counters = dict(state.get("counters") or {})
            counters["check_retries"] = counters.get("check_retries", 0) + 1
            ev.emit("check_failed", errors=[f.msg[:500] for f in blocking][:20], retries=counters["check_retries"])
            if counters["check_retries"] > node.budget.max_check_retries:
                return {"counters": counters, "outcome": {**self._exhausted("max_check_retries"),
                                                           "reason": "check_retries_exhausted: " + "; ".join(
                                                               f.msg for f in blocking[:5])}}
            path = layout.node_feedback_path(ws, node.run_path, counters["check_retries"])
            path.parent.mkdir(parents=True, exist_ok=True)
            body = "deliver exit=submit 未通过产物校验，宿主已拒收。请派有写权的子 agent 修复后再交付：\n" + "\n".join(
                f"- [{f.code}] {f.msg}" for f in blocking)
            path.write_text(f"<!-- source: product_checks -->\n{body}\n", encoding="utf-8")
            blocks.open(KIND_CHECK_FAILURE, target_agent=agent, node_run_key=node.run_path,
                        round=counters["check_retries"], payload_ref=_rel(ws, path))
            return {"counters": counters, "host_blocks": blocks.to_state(), "next": agent}
        audit = self._review_audit(state, gate.digest)
        for row in audit:
            ev.emit(row["event"], level="warn", **{k: v for k, v in row.items() if k != "event"})
        outcome = terminal_outcome(payload)
        return {"audit": audit, "outcome": {**outcome, "digest": gate.digest}}

    def _review_audit(self, state: NodeState, digest: str) -> list[dict]:
        """§6.2 soft review: warn only (D4)."""
        if not self.node.agents_of("reviewer"):
            return []
        last = self.node_status(state)["last_verdict"]
        if not last or last.get("decision") != "allow_submit":
            return [{"event": "submit_without_review", "last_decision": (last or {}).get("decision")}]
        if last.get("reviewed_digest") and last["reviewed_digest"] != digest:
            return [{"event": "submit_after_rework_unreviewed", "reviewed_digest": last["reviewed_digest"],
                     "digest": digest}]
        return []

    def _recursion_limit(self) -> int:
        if self.node.budget.recursion_limit is not None:
            return self.node.budget.recursion_limit
        total = sum(int(self.node.agent(a).max_turns or DEFAULT_MAX_TURNS) for a in self.node.all_agents)
        return max(total * 2 + 10, 2 * self.node.budget.max_dispatches + 10, 32)

    def run(self) -> NodeOutcome:
        init: NodeState = {"node": self.node.id, "rev": self.node.rev, "step": 0, "attempts": {}, "history": [],
                           "seq": 0, "log": [], "host_blocks": [], "grants": {}, "counters": {}, "audit": [],
                           "outcome": None}
        limit = self._recursion_limit()
        try:
            final = self.graph.invoke(init, {"recursion_limit": limit})
        except NodeStopped as exc:
            return NodeOutcome("stopped", str(exc))
        except NodeFatal as exc:
            return NodeOutcome("failed", str(exc), fatal=True, code="fatal")
        except TransientTurnError as exc:
            return NodeOutcome("failed", f"transient_error: 重试后仍失败：{exc}", code="transient_error")
        except Exception as exc:  # noqa: BLE001 — LangGraph GraphRecursionError et al.
            name = type(exc).__name__
            if "Recursion" in name or "recursion" in str(exc).lower():
                return NodeOutcome("failed", f"recursion_limit: 超过 LangGraph 保险丝 {limit}：{exc}",
                                   code="recursion_limit")
            raise
        out = final.get("outcome") or {"kind": "failed", "reason": "graph ended without outcome"}
        reason = out.get("reason") or ""
        return NodeOutcome(out["kind"], reason, out.get("redo"), int(final.get("step") or 0),
                           dict(final.get("attempts") or {}), code=out.get("code") or reason.split(":")[0],
                           audit=list(final.get("audit") or []))
