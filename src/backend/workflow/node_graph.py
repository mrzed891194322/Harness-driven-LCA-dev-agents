"""Inner graph (WORKFLOW_DESIGN §2): one LangGraph StateGraph per queue item, built from the node's agents + flow.

Each graph node = one agent turn: build prompt -> driver.run_turn -> host re-validates the submit -> route.
Routing reads structured submit (status / verdict), or turn-end for assistants (no submit).
Back edges count against ``max``. Node-wide ``max_steps`` removed; per-agent ``max_turns`` + optional
``flow.recursion_limit`` / ``flow.same_tool_limit`` are the fuses. Transport or model errors without a
submit and without ``abort_reason`` are retried once by the graph (RetryPolicy, ``max_attempts=2``).
No checkpointer: a stopped or crashed node reruns whole.

Connection-error budgets (the two paths are alternatives, not a product):

* Provider path, one host turn: settle_guard waits 10s, 30s, 60s, then a fourth provider
  error sets ``abort_reason=model_error``. That return is not an RPC exception, so
  ``PiDriver`` does not also apply its 10s/30s RPC waits.
* Flow path, T2/T3 orchestrator and reviewer only: after that exhaustion, one more host
  turn (``FLOW_CONNECTION_MAX_ATTEMPTS=2``). The second turn has its own settle_guard
  budget. Worst case on this path: 2 × 4 = 8 provider requests, waits
  2 × (10+30+60) seconds plus one existing graph ``retry_interval`` (default 2s).
* RPC path, unchanged: ``session.run_turn`` raises, ``PiDriver`` waits 10s then 30s
  (3 calls), then the graph retries that function once. Worst case: 2 × 3 = 6 RPCs.
  settle_guard waits do not run on a raised RPC.
* Shared graph cap: ``max_attempts=2``. A provider retry and an RPC retry cannot open
  a third graph attempt. Auth, quota, capacity, and timeout with ``model_error`` are
  not flow-retried. An existing artifact without submit is not success. T1 is unchanged.
"""
from __future__ import annotations

import operator
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.types import RetryPolicy

from backend.workflow import layout
from backend.workflow.checks import review_claims_gate_errors
from backend.workflow.config import SUBMIT_FIELD, TERMINALS, Node, Spec
from backend.workflow.connection_errors import is_confirmed_connection_error
from backend.workflow.events import EventLog
from backend.workflow.host_blocks import (
    KIND_CHECK_FAILURE,
    KIND_REWORK,
    HostBlockStore,
    ReviewState,
)
from backend.workflow.inject import injection_event_payload, write_session_injection_doc
from backend.workflow.turn import AgentDriver, PromptBuilder, TurnRequest

from harness.tools.mcp.submit.schemas import validate as validate_submit

# Later assign_executor summaries become executor rework text. T1 is not included.
_ASSIGN_SUMMARY_NODES = frozenset({
    "lci-triage-01",
    "lci-triage-04",
    "lci-mapping-01",
    "lci-mapping-04",
})

# One extra host turn after settle_guard exhausts a confirmed connection error.
# Equivalent to RetryPolicy max_attempts=2, and it shares that graph cap.
FLOW_CONNECTION_MAX_ATTEMPTS = 2
_FLOW_CONNECTION_AGENTS = frozenset({"orchestrator", "reviewer"})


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
    last: dict[str, dict]
    history: Annotated[list[dict], operator.add]
    feedback: str | None
    host_blocks: list[dict]
    review: dict | None
    edges: dict[str, int]  # back-edge use counts, "from|when"
    checks: int  # host-check failures so far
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
    code: str = ""  # short reason code for status.json (no_submit subtype, back_edge_limit, ...)


@dataclass
class NodeContext:
    workspace: Path
    run_id: str
    driver: AgentDriver
    prompt_builder: PromptBuilder
    specs: dict[str, Spec]
    events: EventLog  # bound to node / rev
    host_checks: Callable[[Node], list[str]]
    stop_requested: Callable[[], bool] = lambda: False
    redo_targets: dict[str, list[str]] = field(default_factory=dict)  # {earlier node: [produce rel paths]}
    redo: dict | None = None  # why this queue item exists (redo segment)
    retry_interval: float = 2.0


def _issues_text(issues: list[dict]) -> str:
    return "\n".join(f"- 位置：{i.get('where', '')}；问题：{i.get('problem', '')}；应为：{i.get('expected', '')}"
                     for i in issues)


def _verdict_agent_names(node: Node) -> list[str]:
    return [name for name in node.agents if node.kind(name) == "verdict"]


def _review_gate_blocks_done(node: Node, state: NodeState) -> str | None:
    """When the node has a verdict agent, orch ``done`` requires latest reviewer ``approve``."""
    names = _verdict_agent_names(node)
    if not names:
        return None
    last = state.get("last") or {}
    for name in names:
        sub = last.get(name)
        if not sub or sub.get("verdict") != "approve":
            if sub and sub.get("verdict") == "reject":
                return "审核者上一轮为 reject，不得直接 done"
            return "审核者尚未 approve，不得直接 done"
    return None


def _submit_event(sub: dict) -> dict:
    keep = {k: sub[k] for k in ("status", "verdict", "target_node", "artifact", "field") if k in sub}
    for k in ("summary", "reason", "comment", "evidence", "requested_change"):
        if sub.get(k):
            keep[k] = str(sub[k])[:500]
    if "issues" in sub:
        keep["issues"] = len(sub["issues"])
    if "artifacts" in sub:
        keep["artifacts"] = sub["artifacts"][:20]
    return keep


def _t2_t3_connection_flow(node_id: str, agent: str) -> bool:
    """T2/T3 reviewer and orchestrator only. T1 and executors stay on the old path."""
    if agent not in _FLOW_CONNECTION_AGENTS:
        return False
    return node_id.startswith("lci-triage-") or node_id.startswith("lci-mapping-")


class NodeGraph:
    def __init__(self, node: Node, ctx: NodeContext) -> None:
        self.node, self.ctx = node, ctx
        self.art = ctx.workspace / "artifacts"
        # Agents whose current graph attempt already spent the one connection retry.
        self._conn_flow_open: set[str] = set()
        graph = StateGraph(NodeState)
        retry = RetryPolicy(max_attempts=2, initial_interval=ctx.retry_interval, jitter=False,
                            retry_on=TransientTurnError)
        agents = list(node.agents)
        for agent in agents:
            graph.add_node(agent, self._agent_fn(agent), retry_policy=retry)
            graph.add_conditional_edges(agent, self._route, {**{a: a for a in agents}, END: END})
        graph.set_entry_point(node.flow.start)
        self.graph = graph.compile()

    # ---------- routing ----------
    @staticmethod
    def _route(state: NodeState) -> str:
        return END if state.get("outcome") else state["next"]

    def _terminal(self, terminal: str, agent: str, sub: dict, reason: str, state: NodeState) -> dict:
        if terminal == "done":
            return {"kind": "passed", "reason": reason}
        if terminal == "blocked":
            return {"kind": "blocked", "reason": sub.get("reason") or reason}
        if terminal == "redo_upstream":
            redo = (state.get("last") or {}).get(self.node.flow.start) or {}
            executor_last = next((v for k, v in (state.get("last") or {}).items()
                                  if self.node.kind(k) == "artifact" and v.get("status") == "redo_upstream"), redo)
            return {"kind": "redo_upstream", "reason": reason, "redo": dict(executor_last)}
        if sub.get("status") == "redo_upstream" and self.node.kind(agent) == "artifact":
            reason = "redo_needs_reviewer"
        return {"kind": "failed", "reason": sub.get("reason") if sub.get("verdict") == "terminate" else reason}

    def _next(self, agent: str, sub: dict | None, state: NodeState, update: dict) -> None:
        kind = self.node.kind(agent)
        if kind is None:
            value = None  # assistant: unconditional edge only
            reason_key = "turn_end"
        else:
            value = (sub or {}).get(SUBMIT_FIELD[kind])
            reason_key = str(value)
        edge = next((e for e in self.node.outgoing(agent) if e.when in (value, None)), None)
        if edge is None:
            update["outcome"] = {"kind": "failed", "reason": f"no_edge: {agent} {reason_key}"}
            return
        to, reason, count = edge.to, f"{agent}:{reason_key}", None
        if edge.max is not None:
            counts = dict(state.get("edges") or {})
            key = f"{agent}|{edge.when}"
            count = counts.get(key, 0) + 1
            counts[key] = count
            update["edges"] = counts
            if count > edge.max:
                to, reason = self.node.flow.on_exhausted, "back_edge_limit"
        self.ctx.events.emit("route", agent=agent, attempt=update["attempts"][agent], step=update["step"],
                             frm=agent, when=value, to=to, back_edge_count=count, max=edge.max)
        if to in TERMINALS:
            update["outcome"] = self._terminal(to, agent, sub, reason, state)
        else:
            update["next"] = to

    # ---------- one agent turn ----------
    def _agent_fn(self, agent: str):
        node, ctx = self.node, self.ctx
        kind = node.kind(agent)

        def fn(state: NodeState) -> dict:
            if ctx.stop_requested():
                raise NodeStopped(f"{node.run_key} 被用户停止")
            blocks = HostBlockStore.from_state(state.get("host_blocks"), state.get("review"))
            attempts = dict(state.get("attempts") or {})
            step = int(state.get("step") or 0) + 1
            attempt = attempts.get(agent, 0) + 1
            last = dict(state.get("last") or {})
            executor_last = next((v for k, v in last.items() if node.kind(k) == "artifact"), None)
            context = {"redo": ctx.redo, "executor_last": executor_last, "redo_targets": ctx.redo_targets}
            # Rework feedback: writers always; verdict re-entry (attempt>1) gets prior reject
            # issues so inject can build <re_review> (Cursor B).
            if node.is_writer(agent):
                feedback = state.get("feedback")
            elif kind == "verdict" and attempt > 1:
                feedback = state.get("feedback")
            elif node.is_primary(agent) and not node.is_writer(agent):
                feedback = state.get("feedback")
            else:
                feedback = None
            prompt = ctx.prompt_builder(node, agent, attempt, feedback, ctx.specs, context)
            ws = self.ctx.workspace
            submit_context = {
                "kind": kind or "assistant", "artifacts_root": str(layout.artifacts_root_for_submit(ws, self.node)),
                "produces": [{"path": str(layout.produce_target(ws, self.node, p.path)), "schema": ctx.specs[p.spec].schema_}
                             for p in self.node.produces] if kind == "artifact" else [],
                "redo_targets": ctx.redo_targets, "executor_last": executor_last,
            }
            # One independent session per role; every re-entry keeps that role's history.
            session_key = f"{node.run_key}.{agent}"
            req = TurnRequest(node=node, agent=agent, attempt=attempt, prompt=prompt, workspace=ctx.workspace,
                              run_id=ctx.run_id, session_key=session_key,
                              resume=attempt > 1, step=step,
                              extra={"submit_context": submit_context})
            system_fn = getattr(ctx.prompt_builder, "system", None)
            if system_fn is not None:
                req.extra["system"] = system_fn(node, agent)
            ev = ctx.events.bind(agent=agent, attempt=attempt, step=step)
            build_inj = getattr(ctx.prompt_builder, "build_session_injection_report", None)
            if callable(build_inj):
                try:
                    report = build_inj(
                        node,
                        agent,
                        attempt=attempt,
                        user_prompt=prompt,
                        run_id=ctx.run_id,
                    )
                    session_doc = ""
                    root = getattr(ctx.prompt_builder, "root", None)
                    if root is not None:
                        dest = write_session_injection_doc(
                            Path(root), report, workspace=ctx.workspace
                        )
                        # Prefer workspace-relative path (随案可查); fall back to repo-relative.
                        for base in (ctx.workspace.parent, Path(root), ctx.workspace):
                            try:
                                session_doc = dest.relative_to(base).as_posix()
                                break
                            except ValueError:
                                continue
                        else:
                            session_doc = str(dest)
                    ev.emit("injection", **injection_event_payload(report, session_doc=session_doc))
                except Exception as exc:  # noqa: BLE001
                    ev.emit(
                        "injection",
                        schema="harness.injection.session/2",
                        ok=False,
                        planned={},
                        actual={"ok": False, "failed": [{"path": "(session_injection)", "error": str(exc)[:300]}]},
                        sections={},
                        session_doc="",
                    )
            else:
                describe = getattr(ctx.prompt_builder, "describe_injection", None)
                if callable(describe):
                    try:
                        snap = describe(node, agent)
                        ev.emit("injection", planned=snap.get("planned"), actual=snap.get("actual"))
                    except Exception:  # noqa: BLE001
                        ev.emit(
                            "injection",
                            planned={},
                            actual={"ok": False, "failed": [{"path": "(describe)", "error": "describe_injection failed"}]},
                        )
            ev.emit("turn_start", model=node.agents[agent].model, resume=req.resume)
            result = ctx.driver.run_turn(req)
            ev.emit("turn_end", submitted=result.submit is not None, abort_reason=result.abort_reason,
                    error=result.error[:500], aborted=result.aborted, nudges=result.nudges)
            if result.fatal:
                self._conn_flow_open.discard(agent)
                raise NodeFatal(f"{node.run_key} 致命错误：{result.error}")
            if result.submit is not None:
                self._conn_flow_open.discard(agent)
            if result.submit is None:
                if ctx.stop_requested():
                    raise NodeStopped(f"{node.run_key} 被用户停止（{agent} 第 {attempt} 轮中断）")
                flow = self._connection_flow_decision(agent, result, ev)
                if flow == "retry":
                    raise TransientTurnError(result.error or "connection error")
                if result.error and not result.abort_reason and not result.aborted:
                    self._conn_flow_open.discard(agent)
                    raise TransientTurnError(result.error)
                self._conn_flow_open.discard(agent)
                if kind is None and not result.aborted and not result.abort_reason:
                    # assistant: turn end without submit → unconditional route
                    attempts[agent] = attempt
                    update = {"attempts": attempts, "step": step, "last": last,
                              "history": [{"agent": agent, "attempt": attempt, "assistant_turn_end": True}]}
                    self._next(agent, None, state, update)
                    return update
                why = result.abort_reason or ("aborted" if result.aborted else "no_submit")
                detail = f"no_submit: {agent} 未成功提交（{why}）" + (f"：{result.error}" if result.error else "")
                if flow == "exhausted":
                    detail += (
                        f"；连接中断，流程层已重试 1 次仍失败"
                        f"（flow_attempt={FLOW_CONNECTION_MAX_ATTEMPTS}/{FLOW_CONNECTION_MAX_ATTEMPTS}，"
                        f"classification=connection）"
                    )
                return {"attempts": {**attempts, agent: attempt}, "step": step,
                        "outcome": {"kind": "failed", "reason": detail, "code": why}}
            if kind is None:
                return {"attempts": {**attempts, agent: attempt}, "step": step,
                        "outcome": {"kind": "failed",
                                    "reason": f"assistant_submit: {agent} 无交卷职责却调用了 submit"}}
            sub = {k: v for k, v in result.submit.items() if k not in ("submitted_at", "agent")}
            attempts[agent] = attempt
            update: dict[str, Any] = {"attempts": attempts, "step": step, "last": {**last, agent: sub},
                                      "history": [{"agent": agent, "attempt": attempt, **sub}]}
            errors = validate_submit(kind, sub, submit_context, check_files=False)
            if errors:
                ev.emit("submit_rejected", errors=errors, by="host")
                update["outcome"] = {"kind": "failed", "reason": "submit_invalid: " + "; ".join(errors)}
                return update
            ev.emit("submit", **_submit_event(sub))
            if kind == "verdict" and sub.get("verdict") == "approve":
                gate_errs = review_claims_gate_errors(ctx.workspace, node, ctx.specs)
                if gate_errs:
                    ev.emit("submit_rejected", errors=gate_errs, by="host", gate="review_claims_gate")
                    lead = "claims 复检未通过，不得 approve：\n" + "\n".join(f"- {e}" for e in gate_errs)
                    update["feedback"] = self._write_feedback(attempt, "review_claims_gate", lead)
                    update["next"] = agent
                    return update
                # Resolved review: do not carry stale reject text into the orchestrator <rework>.
                update["feedback"] = None
                blocks.review = ReviewState(status="approved", mode=blocks.review.mode or "review")
                closed = blocks.close_rework_and_check_failures(by=agent, reason="review_approve")
                if closed:
                    ev.emit("host_blocks_closed", ids=closed, reason="review_approve")
            if kind == "artifact" and sub["status"] == "done":
                gate = _review_gate_blocks_done(node, state)
                if gate:
                    primary = node.primary
                    ev.emit("submit_rejected", errors=[gate], by="host", gate="review_gate")
                    lead = (
                        f"{gate}。请先用 assign_executor 派写作者返工，修完后再 assign_reviewer；"
                        "勿在未获 approve 时 submit done。\n"
                    )
                    update["feedback"] = self._write_feedback(
                        attempts.get(primary, attempt), "review_gate", lead
                    )
                    update["next"] = primary
                    return update
                errs = ctx.host_checks(node)
                ev.emit("host_checks", ok=not errs, errors=errs[:50])
                if errs:
                    checks = int(state.get("checks") or 0) + 1
                    update["checks"] = checks
                    if checks > node.flow.max_check_retries:
                        update["outcome"] = {"kind": "failed", "reason": "host_checks_limit: " + "; ".join(errs[:5])}
                        return update
                    fb_text = self._write_feedback(
                        attempt,
                        "host_checks",
                        "宿主检查未通过，只改这些问题，其他保持不变：\n"
                        + "\n".join(f"- {e}" for e in errs),
                    )
                    update["feedback"] = fb_text
                    fb_path = layout.node_feedback_path(
                        self.ctx.workspace, node.run_key, attempt, node.id
                    )
                    target = "executor" if ("executor" in node.agents and node.kind("executor") is None) else agent
                    blocks.open_check_failure(
                        target_agent=target,
                        node_run_key=node.run_key,
                        source_agent=agent,
                        feedback_path=str(fb_path),
                        round=attempt,
                    )
                    fix = target
                    ev.emit("route", frm=agent, when="checks_failed", to=fix, back_edge_count=checks,
                            max=node.flow.max_check_retries)
                    update["next"] = fix
                    return update
            if kind == "artifact" and sub["status"] == "redo_upstream":
                ev.emit("redo_requested", target=sub["target_node"], artifact=sub["artifact"], field=sub["field"])
            if kind == "verdict" and sub["verdict"] == "reject":
                lead = ("回溯请求未获批准：问题在本节点自行修正，不再请求回溯，只改这些问题：\n"
                        if (executor_last or {}).get("status") == "redo_upstream"
                        else "审核者送回，只改这些问题，其他保持不变：\n")
                start_attempt = attempts.get(node.flow.start, 1)
                fb_text = self._write_feedback(start_attempt, "reviewer", lead + _issues_text(sub["issues"]))
                update["feedback"] = fb_text
                fb_path = layout.node_feedback_path(
                    self.ctx.workspace, node.run_key, start_attempt, node.id
                )
                edge = next((e for e in node.outgoing(agent) if e.when == "reject"), None)
                target = edge.to if edge else node.flow.start
                blocks.open_rework(
                    target_agent=target,
                    node_run_key=node.run_key,
                    source_agent=agent,
                    feedback_path=str(fb_path),
                    round=start_attempt,
                )
                blocks.review = ReviewState(status="rejected", mode=blocks.review.mode or "review")
            if kind == "verdict" and sub["verdict"] == "approve_redo_upstream":
                ev.emit("redo_approved", target=(executor_last or {}).get("target_node"), comment=sub.get("comment", ""))
            self._remember_assign_summary(agent, sub, state, update, attempt)
            blk, rev = blocks.to_state()
            update["host_blocks"] = blk
            update["review"] = rev
            self._next(agent, sub, state, update)
            return update

        return fn

    def _connection_flow_decision(self, agent: str, result, ev) -> str:
        """``retry`` raises one graph retry; ``exhausted`` keeps the original no_submit.

        An artifact on disk does not count: this only runs when ``submit`` is missing.
        Auth, quota, capacity, and timeout are not confirmed connection errors.
        """
        if result.submit is not None or result.fatal:
            return ""
        if result.abort_reason != "model_error":
            return ""
        if not _t2_t3_connection_flow(self.node.id, agent):
            return ""
        if not is_confirmed_connection_error(result.error):
            return ""
        original = (result.error or "")[:500]
        if agent not in self._conn_flow_open:
            self._conn_flow_open.add(agent)
            ev.emit(
                "connection_flow_retry",
                classification="connection",
                flow_attempt=1,
                max_attempts=FLOW_CONNECTION_MAX_ATTEMPTS,
                abort_reason=result.abort_reason,
                error=original,
            )
            return "retry"
        ev.emit(
            "connection_flow_exhausted",
            classification="connection",
            flow_attempt=FLOW_CONNECTION_MAX_ATTEMPTS,
            max_attempts=FLOW_CONNECTION_MAX_ATTEMPTS,
            abort_reason=result.abort_reason,
            error=original,
        )
        return "exhausted"

    def _remember_assign_summary(
        self, agent: str, sub: dict, state: NodeState, update: dict, attempt: int
    ) -> None:
        """T2/T3 only: a later assign_executor summary is executor-visible rework text.

        Reviewer issues already stored in feedback stay. The first dispatch is not
        treated as rework. T1 nodes are not in this set.
        """
        if self.node.id not in _ASSIGN_SUMMARY_NODES:
            return
        if self.node.kind(agent) != "artifact" or sub.get("status") != "assign_executor":
            return
        summary = str(sub.get("summary") or "").strip()
        if not summary:
            return
        prior = str(update.get("feedback") or state.get("feedback") or "").strip()
        executor_already = int((state.get("attempts") or {}).get("executor") or 0) >= 1
        if not executor_already and not prior:
            return
        block = "编排者派工说明：\n" + summary
        merged = prior if block in prior else (f"{prior}\n\n{block}".strip() if prior else block)
        update["feedback"] = self._write_feedback(attempt, "assign_executor", merged)

    def _write_feedback(self, attempt: int, source: str, text: str) -> str:
        path = layout.node_feedback_path(
            self.ctx.workspace, self.node.run_key, attempt, self.node.id
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"<!-- source: {source} -->\n{text}\n", encoding="utf-8")
        self.ctx.events.emit("feedback_written", attempt=attempt, source=source, path=str(path))
        return text

    def _recursion_limit(self) -> int:
        """LangGraph fuse: explicit flow.recursion_limit, else derive from per-agent max_turns."""
        from backend.workflow.config import DEFAULT_MAX_TURNS
        if self.node.flow.recursion_limit is not None:
            return self.node.flow.recursion_limit
        total = 0
        for name, agent in self.node.agents.items():
            deliver = agent.definition.deliver
            turns = agent.max_turns or (deliver.max_turns if deliver else DEFAULT_MAX_TURNS)
            total += int(turns)
        # graph steps ≈ agent turns + routing; leave headroom without locking a single magic path
        return max(total * 2 + 10, 32)

    def run(self) -> NodeOutcome:
        init: NodeState = {
            "node": self.node.id,
            "rev": self.node.rev,
            "step": 0,
            "attempts": {},
            "last": {},
            "history": [],
            "feedback": None,
            "host_blocks": [],
            "review": None,
            "edges": {},
            "checks": 0,
            "outcome": None,
        }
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
                           dict(final.get("attempts") or {}), code=out.get("code") or reason.split(":")[0])
