"""Inner graph (WORKFLOW_DESIGN §2): one LangGraph StateGraph per queue item, built from the node's agents + flow.

Each graph node = one agent turn: build prompt -> driver.run_turn -> host re-validates the submit -> route.
Routing reads structured submit via binding ``route_field`` (§3.8.5); every agent must submit.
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

import hashlib
import json
import operator
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.types import RetryPolicy

from backend.workflow import layout
from backend.workflow.config import TERMINALS, Node, Spec
from backend.workflow.connection_errors import is_confirmed_connection_error
from backend.workflow.events import EventLog
from backend.workflow.host_blocks import (
    KIND_RESULT,
    KIND_CHECK_FAILURE,
    KIND_REWORK,
    HostBlockStore,
    ReviewState,
)
from backend.workflow.inject import injection_event_payload, write_session_injection_doc, read_feedback
from backend.workflow.legacy_compat import remember_assign_summary as legacy_assign_summary
from backend.workflow.node_exits import terminal_outcome
from backend.workflow.outcome_effects import commit as commit_outcome_patch
from backend.workflow.turn import AgentDriver, PromptBuilder, TurnRequest

from harness.tools.shared.spec_runtime.binding import SpecBinding, binding_document
from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.submit_evaluate import archived_payload, evaluate, normalize_submit_payload
from harness.tools.shared.spec_runtime.submit_tool import decision_to_errors, document_to_binding
from harness.tools.shared.spec_runtime.work_context import build_work_context

# One extra host turn after settle_guard exhausts a confirmed connection error.
# Equivalent to RetryPolicy max_attempts=2, and it shares that graph cap.
FLOW_CONNECTION_MAX_ATTEMPTS = 2
_IMMEDIATE_GATE_CODES = frozenset({
    "redo_target_invalid",
    "redo_artifact_invalid",
    "approve_while_redo_pending",
    "redo_not_requested",
    "redo_payload_missing",
    "artifacts_incomplete",
    "outcome_field_forbidden",
})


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
    results: list[dict]
    host_blocks: list[dict]
    review: dict | None
    pending_redo: dict | None
    orchestrator_host_gated: bool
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
    repo_root: Path | None = None  # otherwise use the host injector's configured root


def _issues_text(issues: list[dict]) -> str:
    return "\n".join(f"- 位置：{i.get('where', '')}；问题：{i.get('problem', '')}；应为：{i.get('expected', '')}"
                     for i in issues)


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

    def _repo_root(self) -> Path:
        if self.ctx.repo_root is not None:
            return Path(self.ctx.repo_root)
        root = getattr(self.ctx.prompt_builder, "root", None)
        if root is not None:
            return Path(root)
        raise ValueError("missing host repository root for spec resolution")

    def _turn_storage(self, req: TurnRequest) -> Path:
        storage = self.ctx.workspace / "tmp" / "pi-workflow" / self.ctx.run_id / req.session_key
        storage.mkdir(parents=True, exist_ok=True)
        return storage

    def _write_turn_binding_context(
        self,
        node: Node,
        agent: str,
        attempt: int,
        req: TurnRequest,
        state: NodeState,
        last: dict,
        executor_last: dict | None,
    ) -> tuple[Path, Path, dict[str, Any]]:
        root = self._repo_root()
        bind_doc = binding_document(root, node, agent)
        storage = self._turn_storage(req)
        bind_path = storage / "spec_binding.json"
        bind_path.write_text(json.dumps(bind_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        review_state = state.get("review")
        pending_redo = state.get("pending_redo")
        work_doc = build_work_context(
            root,
            self.ctx.workspace,
            node,
            agent,
            specs=self.ctx.specs,
            round_no=attempt,
            binding_doc=bind_doc,
            redo_targets=self.ctx.redo_targets,
            executor_last=executor_last,
            review=review_state,
            pending_redo=pending_redo,
        )
        wc_path = storage / "work_context.json"
        wc_path.write_text(json.dumps(work_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        req.extra["spec_binding_path"] = str(bind_path)
        req.extra["work_context_path"] = str(wc_path)
        req.extra["submit_context"] = work_doc
        return bind_path, wc_path, work_doc

    def _node_has_review_target(self, node: Node) -> bool:
        root = self._repo_root()
        for name in node.agents:
            try:
                spec = node.spec_binding(root, name)
            except Exception:  # noqa: BLE001
                continue
            if (getattr(spec, "on_enter", None) or {}).get("review_target"):
                return True
        return False

    def _review_target_agents(self, node: Node) -> list[str]:
        root = self._repo_root()
        out: list[str] = []
        for name in node.agents:
            try:
                spec = node.spec_binding(root, name)
            except Exception:  # noqa: BLE001
                continue
            if (getattr(spec, "on_enter", None) or {}).get("review_target"):
                out.append(name)
        return out

    def _host_read_submit(self, result, req: TurnRequest) -> tuple[dict[str, Any], str]:
        node, agent, attempt = req.node, req.agent, req.attempt
        agent_dir = layout.node_dir(self.ctx.workspace, node.run_key) / agent
        arch = agent_dir / f"attempt_{attempt}" / "submit.json"
        paths: list[Path] = []
        submit_path = getattr(result, "submit_path", None)
        if submit_path:
            p = Path(submit_path)
            if p.is_file():
                paths.append(p)
        if arch.is_file():
            paths.append(arch)
        stable = agent_dir / "submit.json"
        if stable.is_file():
            paths.append(stable)
        if not paths and isinstance(result.submit, dict):
            arch.parent.mkdir(parents=True, exist_ok=True)
            arch.write_text(json.dumps(result.submit, ensure_ascii=False, indent=2), encoding="utf-8")
            paths.append(arch)
        if not paths:
            raise ValueError("submit_unreadable")
        data_path = paths[0]
        raw_bytes = data_path.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        if req.extra.get("lca_harness_bound"):
            from harness.tools.shared.spec_runtime.submit_tool import accepted_record

            record = accepted_record(Path(req.extra["spec_binding_path"]), attempt)
            if not record.is_file() or hashlib.sha256(record.read_bytes()).hexdigest() != sha:
                raise ValueError("submit differs from the accepted envelope")
        try:
            raw = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"submit_unreadable: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError("submit_unreadable: not an object")
        return raw, sha

    def _next(
        self,
        agent: str,
        sub: dict | None,
        state: NodeState,
        update: dict,
        binding: SpecBinding,
    ) -> None:
        value = (sub or {}).get(binding.route_field)
        reason_key = str(value) if value is not None else "?"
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
        self.ctx.events.emit(
            "route",
            agent=agent,
            attempt=update["attempts"][agent],
            step=update["step"],
            frm=agent,
            when=value,
            to=to,
            back_edge_count=count,
            max=edge.max,
        )
        if to in TERMINALS:
            pending = update.get("pending_redo", state.get("pending_redo"))
            update["outcome"] = terminal_outcome(to, agent, sub or {}, reason, pending_redo=pending)
        else:
            update["next"] = to


    def _orchestrator_route_context(self, last: dict, attempts: dict[str, int]) -> dict[str, Any]:
        """Pass previous-role submit metadata for orchestrator <route_state> injection."""
        prev_name = ""
        prev: dict[str, Any] | None = None
        inject_last: dict[str, Any] = {}
        for name, rec in (last or {}).items():
            inject_last[name] = dict(rec) if isinstance(rec, dict) else rec
            if name != "orchestrator" and isinstance(rec, dict):
                prev_name, prev = str(name), inject_last[name]
        if not prev_name or prev is None:
            return {}
        if not prev.get("submitted_at"):
            n = attempts.get(prev_name)
            if n:
                path = layout.node_dir(self.ctx.workspace, self.node.run_key) / prev_name / f"attempt_{n}" / "submit.json"
                if path.is_file():
                    try:
                        raw = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, UnicodeError, ValueError):
                        raw = None
                    if isinstance(raw, dict) and raw.get("submitted_at"):
                        prev["submitted_at"] = raw["submitted_at"]
        if not prev.get("outputs_digest"):
            ctx = self.ctx
            spec_map = {p.spec: ctx.specs[p.spec] for p in self.node.produces if p.spec in ctx.specs}
            prev["outputs_digest"] = outputs_digest(ctx.workspace, self.node, spec_map)
        return {"last": inject_last, "outputs_digest": prev.get("outputs_digest") or ""}

    # ---------- one agent turn ----------
    def _agent_fn(self, agent: str):
        node, ctx = self.node, self.ctx
        writer = agent if node.is_writer(agent) else next((w for w in node.agents if node.is_writer(w)), agent)

        def fn(state: NodeState) -> dict:
            if ctx.stop_requested():
                raise NodeStopped(f"{node.run_key} 被用户停止")
            blocks = HostBlockStore.from_state(state.get("host_blocks"), state.get("review"))
            attempts = dict(state.get("attempts") or {})
            step = int(state.get("step") or 0) + 1
            attempt = attempts.get(agent, 0) + 1
            last = dict(state.get("last") or {})
            executor_last = next((last[k] for k in reversed(last)
                                  if not (node.spec_binding(self._repo_root(), k).on_enter or {}).get("review_target")), None)
            context = {
                "review_target": bool((node.spec_binding(self._repo_root(), agent).on_enter or {}).get("review_target")),
                "redo": ctx.redo,
                "executor_last": executor_last,
                "last": last,
                "redo_targets": ctx.redo_targets,
                "host_blocks": state.get("host_blocks"),
                "results": state.get("results"),
            }
            if agent == "orchestrator":
                context.update(self._orchestrator_route_context(last, attempts))
            prompt = ctx.prompt_builder(node, agent, attempt, None, ctx.specs, context)
            session_key = f"{node.run_key}.{agent}"
            req = TurnRequest(
                node=node,
                agent=agent,
                attempt=attempt,
                prompt=prompt,
                workspace=ctx.workspace,
                run_id=ctx.run_id,
                session_key=session_key,
                resume=attempt > 1,
                step=step,
                extra={},
            )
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
            _, _, work_doc = self._write_turn_binding_context(
                node, agent, attempt, req, state, last, executor_last
            )
            ev.emit("turn_start", model=node.agents[agent].model, resume=req.resume)
            render_events = self._turn_storage(req) / "render_events.jsonl"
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
                self._conn_flow_open.discard(agent)
                raise NodeFatal(f"{node.run_key} 致命错误：{result.error}")
            agent_attempt_submit = (
                layout.node_dir(ctx.workspace, node.run_key) / agent / f"attempt_{attempt}" / "submit.json"
            )
            submit_on_disk = agent_attempt_submit.is_file() or getattr(result, "submit_path", None)
            if result.submit is not None or submit_on_disk:
                self._conn_flow_open.discard(agent)
            if result.submit is None and not submit_on_disk:
                if ctx.stop_requested():
                    raise NodeStopped(f"{node.run_key} 被用户停止（{agent} 第 {attempt} 轮中断）")
                flow = self._connection_flow_decision(agent, result, ev)
                if flow == "retry":
                    raise TransientTurnError(result.error or "connection error")
                if result.error and not result.abort_reason and not result.aborted:
                    self._conn_flow_open.discard(agent)
                    raise TransientTurnError(result.error)
                self._conn_flow_open.discard(agent)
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
            attempts[agent] = attempt
            try:
                raw, submit_sha = self._host_read_submit(result, req)
            except ValueError as exc:
                ev.emit("submit_rejected", errors=[str(exc)], by="host")
                return {
                    "attempts": {**attempts, agent: attempt},
                    "step": step,
                    "outcome": {"kind": "failed", "reason": f"submit_invalid: {exc}", "code": "submit_unreadable"},
                }
            spec_map = {p.spec: ctx.specs[p.spec] for p in node.produces if p.spec in ctx.specs}
            fresh_digest = outputs_digest(ctx.workspace, node, spec_map)
            work_doc["outputs_digest"] = fresh_digest
            wc_path = req.extra.get("work_context_path")
            if wc_path:
                Path(wc_path).write_text(json.dumps(work_doc, ensure_ascii=False, indent=2), encoding="utf-8")
            bind_path = Path(req.extra["spec_binding_path"])
            try:
                bind_doc = json.loads(bind_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError):
                bind_doc = None
            try:
                expected_doc = binding_document(self._repo_root(), node, agent)
            except (KeyError, ValueError, OSError) as exc:
                ev.emit("submit_rejected", errors=[str(exc)], by="host")
                return {"attempts": attempts, "step": step, "outcome": {"kind": "failed", "reason": str(exc)}}
            if bind_doc != expected_doc:
                ev.emit("submit_rejected", errors=["binding_drift"], by="host")
                return {"attempts": attempts, "step": step,
                        "outcome": {"kind": "failed", "reason": "submit_invalid: binding_drift", "code": "binding_drift"}}
            on_disk_hash = bind_doc.get("binding_hash") or ""
            if on_disk_hash and work_doc.get("binding_hash") and on_disk_hash != work_doc.get("binding_hash"):
                ev.emit("submit_rejected", errors=["binding_drift"], by="host")
                return {
                    "attempts": {**attempts, agent: attempt},
                    "step": step,
                    "outcome": {"kind": "failed", "reason": "submit_invalid: binding_drift", "code": "binding_drift"},
                }
            try:
                if bind_doc["spec"]["id"] != node.spec_binding(self._repo_root(), agent).id:
                    raise ValueError("unexpected bound spec id")
                binding = document_to_binding(self._repo_root(), bind_doc)
            except (KeyError, ValueError, OSError) as exc:
                ev.emit("submit_rejected", errors=[str(exc)], by="host")
                return {"step": step, "attempts": attempts,
                        "outcome": {"kind": "failed", "reason": f"submit_invalid: {exc}"}}
            root = self._repo_root()
            bound_spec = node.spec_binding(root, agent)
            produce_ctx = [
                {
                    "path": str(layout.produce_target(ctx.workspace, node, p.path)),
                    "schema": ctx.specs[p.spec].schema_ if p.spec in ctx.specs else None,
                }
                for p in node.produces
            ]
            eval_ctx = {
                **work_doc,
                "workspace": ctx.workspace,
                "node": node,
                "specs": ctx.specs,
                "repo_root": root,
                "review": state.get("review"),
                "pending_redo": state.get("pending_redo"),
                "node_has_review_target": self._node_has_review_target(node),
                "review_target_agents": self._review_target_agents(node),
                "bound_spec": bound_spec,
                "results_area": work_doc.get("results_area"),
                "produces": produce_ctx if (node.is_writer(agent) or bound_spec.form == "results") else work_doc.get("produces") or [],
            }
            dec = evaluate(
                binding,
                raw,
                eval_ctx,
                check_files=node.is_writer(agent) or bound_spec.form == "results",
                mode="host",
                agent=agent,
                submit_sha256=submit_sha,
            )
            render_records = []
            if dec.ok and dec.flags.get("delivers") and node.is_writer(agent):
                from harness.tools.shared.spec_runtime.evaluate import derived_findings

                failures = derived_findings(ctx.workspace, node, spec_map, root, render_records)
                if failures:
                    dec.ok = False
                    dec.error_class = "gate"
                    dec.findings.extend(failures)
            # A failed early check can short-circuit node_gate. Its digest is the fresh
            # outputs_digest, computed above before processing this submission.
            host_gate = dec.gate_digest or (fresh_digest if raw.get("gate_digest") else "")
            audit = {"outcome": dec.outcome, "form": dec.form, "gate_digest": host_gate,
                     "outputs_digest": fresh_digest, "findings": [asdict(f) for f in dec.findings]}
            if raw.get("gate_digest") and raw["gate_digest"] != host_gate:
                ev.emit("gate_drift", tool_gate_digest=raw["gate_digest"], **audit)
            sub = normalize_submit_payload(binding, raw, mode="host") if dec.ok else archived_payload(raw)
            update: dict[str, Any] = {
                "attempts": attempts,
                "step": step,
                "last": {**{k: v for k, v in last.items() if k != agent}, agent: sub},
                "history": [{"agent": agent, "attempt": attempt, **sub}],
            }
            if not dec.ok:
                errors = decision_to_errors(dec)
                ev.emit("host_checks", ok=False, errors=errors, spec_id=bound_spec.id, **audit)
                terminal_fail = any(f.code == "terminal_guard_failed" for f in dec.findings)
                if terminal_fail and agent == "orchestrator" and sub.get("status") == "done":
                    gate = "review_gate"
                elif terminal_fail:
                    gate = "terminal_guard"
                else:
                    gate = (
                        "review_target"
                        if any(f.code == "review_target_blocked" for f in dec.findings)
                        else (
                            "review_claims_gate"
                            if any(f.code == "review_claims_gate" for f in dec.findings)
                            else ("host" if dec.error_class != "gate" else "host_checks")
                        )
                    )
                ev.emit("submit_rejected", errors=errors[:20], by="host", gate=gate if dec.error_class == "gate" else None)
                immediate = dec.error_class == "protocol" or any(f.code in _IMMEDIATE_GATE_CODES for f in dec.findings)
                if immediate:
                    update["outcome"] = {"kind": "failed", "reason": "submit_invalid: " + "; ".join(errors[:5])}
                    return update
                checks = int(state.get("checks") or 0) + 1
                update["checks"] = checks
                if checks > node.flow.max_check_retries:
                    update["outcome"] = {"kind": "failed", "reason": "host_checks_limit: " + "; ".join(errors[:5])}
                    return update
                fb_source = (
                    "review_gate"
                    if gate == "review_gate"
                    else ("review_claims_gate" if gate == "review_claims_gate" else "host_checks")
                )
                lead = (
                    "编排者终稿须在审核 approve 之后；"
                    "须 assign_executor 完成交付、assign_reviewer 完成审核后再 submit done：\n"
                    if gate == "review_gate"
                    else (
                        "claims 复检未通过，不得 approve：\n"
                        if gate == "review_claims_gate"
                        else "宿主检查未通过，只改这些问题，其他保持不变：\n"
                    )
                )
                self._write_feedback(
                    attempt,
                    fb_source,
                    lead + "\n".join(f"- {e}" for e in errors[:20]),
                )
                fb_path = layout.node_feedback_path(self.ctx.workspace, node.run_key, attempt, node.id)
                target = writer
                blocks.open_check_failure(
                    target_agent=target,
                    node_run_key=node.run_key,
                    source_agent=agent,
                    feedback_path=str(fb_path),
                    round=attempt,
                )
                update["next"] = target
                blk, rev = blocks.to_state()
                update["host_blocks"] = blk
                update["review"] = rev
                return update
            post_host: list[str] = []
            if (
                sub.get(binding.route_field) == "done"
                and agent == "orchestrator"
                and not state.get("orchestrator_host_gated")
            ):
                post_host = list(ctx.host_checks(node) or [])
                update["orchestrator_host_gated"] = True
            if post_host:
                ev.emit("submit", **_submit_event(sub), **audit)
                ev.emit("host_checks", ok=False, errors=post_host, spec_id=bound_spec.id, **audit)
                ev.emit("submit_rejected", errors=post_host, by="host", gate="host_checks")
                lead = "宿主检查未通过，只改这些问题，其他保持不变：\n"
                self._write_feedback(
                    attempt,
                    "host_checks",
                    lead + "\n".join(f"- {e}" for e in post_host[:20]),
                )
                fb_path = layout.node_feedback_path(self.ctx.workspace, node.run_key, attempt, node.id)
                target = writer
                blocks.open_check_failure(
                    target_agent=target,
                    node_run_key=node.run_key,
                    source_agent=agent,
                    feedback_path=str(fb_path),
                    round=attempt,
                )
                update["next"] = target
                blk, rev = blocks.to_state()
                update["host_blocks"] = blk
                update["review"] = rev
                return update
            merged = commit_outcome_patch(
                {"review": state.get("review"), "pending_redo": state.get("pending_redo")},
                dec.patch,
            )
            if "review" in merged:
                update["review"] = merged["review"]
            if "pending_redo" in merged:
                update["pending_redo"] = merged["pending_redo"]
            if render_records:
                record_path = layout.node_dir(ctx.workspace, node.run_key) / "render_record.json"
                record = render_records[0] if len(render_records) == 1 else render_records
                scratch = record_path.with_suffix(".tmp")
                scratch.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                scratch.replace(record_path)
                for item in render_records:
                    ev.emit("render", **item)
            route_val = sub.get(binding.route_field)
            ev.emit("submit", **_submit_event(sub), **audit)
            ev.emit("host_checks", ok=True, errors=[], spec_id=bound_spec.id, **audit)
            if binding.route_field == "verdict" and route_val == "approve":
                merged_rev = merged.get("review") if isinstance(merged.get("review"), dict) else {}
                digest = str(work_doc.get("outputs_digest") or "")
                blocks.review = ReviewState(
                    status="approved",
                    mode=str(merged_rev.get("mode") or blocks.review.mode or "review"),
                    target_digest=merged_rev.get("target_digest") or blocks.review.target_digest or digest,
                    approved_digest=str(merged_rev.get("approved_digest") or digest),
                )
                update["review"] = blocks.review.to_dict()
                closed = blocks.close_rework_and_check_failures(by=agent, reason="review_approve")
                if closed:
                    ev.emit("host_blocks_closed", ids=closed, reason="review_approve")
            if route_val == "redo_upstream":
                ev.emit("redo_requested", target=sub["target_node"], artifact=sub["artifact"], field=sub["field"])
            if binding.route_field == "verdict" and route_val == "reject":
                lead = ("回溯请求未获批准：问题在本节点自行修正，不再请求回溯，只改这些问题：\n"
                        if (executor_last or {}).get("status") == "redo_upstream"
                        else "审核者送回，只改这些问题，其他保持不变：\n")
                start_attempt = attempts.get(node.flow.start, 1)
                self._write_feedback(start_attempt, "reviewer", lead + _issues_text(sub["issues"]))
                fb_path = layout.node_feedback_path(
                    self.ctx.workspace, node.run_key, start_attempt, node.id
                )
                edge = next((e for e in node.outgoing(agent) if e.when == "reject"), None)
                target = edge.to if edge else node.flow.start
                recipients = {target, *(w for w in node.agents if node.is_writer(w))}
                for recipient in sorted(recipients):
                    blocks.open_rework(target_agent=recipient, node_run_key=node.run_key, source_agent=agent,
                                       feedback_path=str(fb_path), round=start_attempt)
                redo_denied = (executor_last or {}).get("status") == "redo_upstream"
                blocks.review = ReviewState(
                    status="rejected",
                    mode="review" if redo_denied else (blocks.review.mode or "review"),
                )
            if binding.route_field == "verdict" and route_val == "approve_redo_upstream":
                ev.emit("redo_approved", target=(executor_last or {}).get("target_node"), comment=sub.get("comment", ""))
            if binding.route_field == "status" and route_val == "assign_reviewer":
                digest = str(work_doc.get("outputs_digest") or "")
                review_st = dict(state.get("review") or {})
                review_st.update(
                    status="pending",
                    mode=review_st.get("mode") or "review",
                    target_digest=digest,
                    approved_digest=None,
                )
                update["review"] = review_st
            if route_val == "redo_upstream" and not self._node_has_review_target(node):
                update["outcome"] = {
                    "kind": "failed",
                    "reason": "redo_needs_reviewer",
                    "code": "redo_needs_reviewer",
                }
                return update
            self._remember_assign_summary(agent, sub, state, blocks, attempt)
            blocks.consume_inbound_blocks(agent, node.run_key, (KIND_RESULT,))
            if dec.form == "results" and dec.flags.get("delivers") and work_doc.get("results_area"):
                from backend.workflow.outcome_effects import plan_results_delivery

                outcome_meta = binding.outcomes.get(str(route_val)) or {}
                delivery_patch = plan_results_delivery(
                    workspace=ctx.workspace,
                    node_id=node.id,
                    node_run_key=node.run_key,
                    agent=agent,
                    round_no=attempt,
                    payload=sub,
                    results_area=str(work_doc.get("results_area")),
                    spec_id=bound_spec.id,
                    edge_to=dec.edge,
                    forward=outcome_meta.get("forward") if isinstance(outcome_meta, dict) else None,
                )
                if delivery_patch.get("results_row"):
                    results = list(state.get("results") or [])
                    results.append(delivery_patch["results_row"])
                    update["results"] = results
                rb = delivery_patch.get("result_block")
                if isinstance(rb, dict) and rb.get("target_agent"):
                    blocks.open_block(
                        KIND_RESULT,
                        target_agent=str(rb["target_agent"]),
                        node_run_key=node.run_key,
                        source_agent=agent,
                        payload_ref=str(rb.get("payload_ref") or ""),
                        round=int(rb.get("round") or attempt),
                        tag=str(rb.get("tag") or "result"),
                        snapshot_sha256=str(rb.get("snapshot_sha256") or ""),
                    )
            patched_review = update.get("review")
            if patched_review and isinstance(patched_review, dict) and route_val not in (
                "approve",
                "reject",
                "approve_redo_upstream",
            ):
                blocks.review = ReviewState.from_dict(patched_review)
            blk, rev = blocks.to_state()
            update["host_blocks"] = blk
            if rev is not None:
                update["review"] = rev
            self._next(agent, sub, state, update, binding)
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
        if not (self.node.id.startswith(("lci-triage-", "lci-mapping-"))
                and self.node.spec_binding(self._repo_root(), agent).form == "receipt"):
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
        self, agent: str, sub: dict, state: NodeState, blocks: HostBlockStore, attempt: int
    ) -> None:
        writer = next((w for w in self.node.agents if self.node.is_writer(w)), None)
        if writer is None:
            return
        executor_attempt = int((state.get("attempts") or {}).get(writer) or 0)
        previous = next((b for b in reversed(blocks.open_blocks_for_agent(writer, self.node.run_key))
                         if b.kind == KIND_REWORK), None)
        prior = read_feedback(Path(previous.payload_ref)) if previous else ""
        merged = legacy_assign_summary(
            self.node,
            agent,
            sub,
            executor_attempt=executor_attempt,
            prior_feedback=prior,
        )
        if merged:
            self._write_feedback(attempt, "assign_executor", merged)
            path = layout.node_feedback_path(self.ctx.workspace, self.node.run_key, attempt, self.node.id)
            blocks.open_rework(target_agent=writer, node_run_key=self.node.run_key, source_agent=agent,
                               feedback_path=str(path), round=attempt)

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
            "host_blocks": [],
            "results": [],
            "review": None,
            "pending_redo": None,
            "orchestrator_host_gated": False,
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
