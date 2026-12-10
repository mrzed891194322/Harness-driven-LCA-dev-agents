"""AgentDriver backed by the project's pi-runtime (pi-coding-agent 1.3.0).

Per agent turn: build a SessionLaunchSpec (system prompt, explicit tools, MCP via the runtime's
createMcpExtension with direct exposure + bindExtensions + readiness check, PathGuard scopes
from v5.access), create or resume the session, run the user prompt, read the submit file.
pi auto-load is off in the runtime (noContextFiles, no skills/templates, project agentDir).

harness-arch-v6 (§4.5, D18–D20): every turn is compiled from the agent file only. File tools by role
(orchestrator / reviewer / worker without ``writes`` -> read-only), user tool packages only for sub-agents,
and the host-bound ``harness_control`` server with the role-filtered system actions.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from backend.core.contracts.session_launch_spec import (
    ModelProfile,
    PermissionPolicy,
    SessionLaunchSpec,
    SystemSection,
)
from backend.workflow import layout
from backend.workflow.access import compute_scope, system_tools
from backend.workflow.connection_errors import is_auth_error, is_connection_error
from backend.workflow.events import EventLog
from backend.workflow.submit_archive import archive_submit
from backend.workflow.turn import TurnRequest, TurnResult

FILE_TOOLS_EXEC = ["read", "ls", "grep", "find", "write", "edit"]
FILE_TOOLS_READ = ["read", "ls", "grep", "find"]


def _visible_mcp_tool_names(allowed_tools: list[str]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for tid in allowed_tools:
        if not tid.startswith("mcp__"):
            continue
        parts = tid.split("__", 2)
        if len(parts) < 3:
            continue
        out.setdefault(parts[1], set()).add(parts[2])
    return out


def preflight_mcp_requires(root: Path, allowed_tools: list[str], bindings=None, audit=None) -> str | None:
    """Check host-injected files declared as kind: file by visible MCP servers."""
    from harness.tools._adapter import load_plugin_contract

    visible = _visible_mcp_tool_names(allowed_tools)
    for server in visible:
        plugin_root = root / layout.TOOLS / server
        harness_yaml = plugin_root / "harness.yaml"
        if not harness_yaml.is_file():
            continue
        contract = load_plugin_contract(plugin_root, server)
        for req in contract.requires:
            if not req.env or req.kind != "file":
                continue
            env = ((bindings or {}).get(server) or {}).get("env") or {}
            value = env.get(req.env)
            ok = bool(value and Path(value).is_file())
            if audit is not None:
                audit.append({"server": server, "env": req.env, "kind": req.kind, "ok": ok})
            if not ok:
                return f"missing_host_file: {req.env}"
    return None


def _plugin_server_configs(root: Path, tools: list[str]) -> dict[str, dict]:
    """Map MCP binding name -> permission/launch cfg from the agent's tool packages (if any)."""
    if not tools:
        return {}
    from harness.tools._adapter import resolve_plugins
    from harness.tools._adapter.adapter import permissions_as_v5_dict

    out: dict[str, dict] = {}
    for plugin in resolve_plugins(root, list(tools)):
        for server in plugin.mcp_servers:
            out[server.name] = permissions_as_v5_dict(server)
    return out


def _permission_ids_for_server(name: str, cfg: dict, *, whitelist: list[str] | None, writer: bool) -> list[str]:
    deny = set(cfg.get("deny_tools") or [])
    if whitelist:
        return [f"mcp__{name}__{t}" for t in whitelist if t not in deny]
    readonly = [t for t in (cfg.get("readonly_tools") or []) if t not in deny]
    write = [t for t in (cfg.get("write_tools") or []) if t not in deny]
    if not writer and (readonly or write):
        return [f"mcp__{name}__{t}" for t in readonly]  # §4.5 step 4: no write_tools without writes
    if readonly or write or deny:
        return [f"mcp__{name}__{t}" for t in readonly + write]
    return [f"mcp__{name}__*"]


def mcp_permission_tools(root: Path, node, agent: str) -> list[str]:
    """User-package MCP tool ids for this agent (none for the orchestrator, D19).

    ``tools`` lists tool package ids under ``harness/tools/<id>/``; ``allow`` narrows per server; sub-agents
    without ``writes`` never get a package's ``write_tools``; ``deny_tools`` are never granted.
    """
    cfg = node.agent(agent)
    if cfg.kind == "orchestrator":
        return []
    allowed: list[str] = []
    for name, server in _plugin_server_configs(root, cfg.tools).items():
        if name == layout.CONTROL_SERVER:
            continue
        allowed += _permission_ids_for_server(name, server, whitelist=cfg.allow.get(name),
                                              writer=node.is_writer(agent))
    return allowed


def _normalize_mcp_command(root: Path, command, args: list[str]) -> tuple[str, list[str]]:
    """Rewrite ``uv run python <repo-rel|abs>`` to host interpreter + absolute script."""
    if command == "uv" and args[:2] == ["run", "python"] and len(args) >= 3:
        script = Path(args[2])
        script_abs = script if script.is_absolute() else (root / script)
        return sys.executable, [str(script_abs), *args[3:]]
    return str(command), [str(a) for a in args]


def effective_file_tools(node, agent: str, *, root: Path | None = None) -> list[str]:
    """§4.5 step 3: only a worker with ``writes`` gets write/edit."""
    return list(FILE_TOOLS_EXEC) if node.is_writer(agent) else list(FILE_TOOLS_READ)


# Fast-fail connection errors only. Timeouts and 502/503/504 stay on the graph's single retry.
# This does not change MODEL_RETRY_DELAYS_S (in-turn provider backoff) or LangGraph max_attempts.
# These waits apply only when session.run_turn raises. A provider error that returns
# abort_reason=model_error does not enter this loop (see node_graph flow retry).
CONNECTION_RETRY_DELAYS_S = (10, 30)


def _sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PiDriver:
    def __init__(self, root: Path, model: ModelProfile, *, runtime: Any = None,
                 credentials_dir: Path | None = None) -> None:
        self.root = root
        self.model = model
        self.credentials_dir = credentials_dir or (root / ".local" / "credentials")
        if runtime is None:
            from backend.pi_client.process import shared_runtime

            runtime = shared_runtime(root)
        self.runtime = runtime
        self.live: set[str] = set()
        self.active: str | None = None  # session_key of the turn in progress (for cancel)

    # ---------- MCP ----------
    def _mcp_bindings(self, req: TurnRequest, submit_file: Path) -> tuple[dict, list[str]]:
        openlca_env: dict[str, str] = {}
        if (self.root / "config.toml").is_file():
            from backend.settings import load_flat

            openlca_env = {
                k: v for k, v in load_flat(self.root).items() if k.startswith("OPENLCA_")
            }
        for key, value in os.environ.items():
            if key.startswith("OPENLCA_") and str(value).strip():
                openlca_env[key] = str(value).strip()
        storage = Path(req.extra.get("storage_dir") or
                       (req.workspace / "tmp/pi-workflow" / req.run_id / req.session_key.replace("/", "__")))
        storage.mkdir(parents=True, exist_ok=True)
        context_path = Path(req.extra.get("control_context_path") or storage / "control_context.json")
        if not context_path.is_file():
            raise McpEnvError(f"missing control context: {context_path}")
        control_env: dict[str, str] = {
            "WORKFLOW_REPO_ROOT": str(self.root.resolve()),
            "WORKFLOW_SUBMIT_FILE": str(submit_file),
            "WORKFLOW_CONTROL_CONTEXT": str(context_path),
            "WORKFLOW_REJECTIONS_FILE": str(req.extra.get("rejections_file") or
                                            submit_file.with_name("submit_rejections.jsonl")),
            "WORKFLOW_RENDER_EVENTS_FILE": str(storage / "render_events.jsonl"),
            "PYTHONPATH": os.pathsep.join(map(str, (self.root, self.root / "src"))),
        }
        server = layout.CONTROL_SERVER
        folder = self.root / layout.control_plugin_dir()
        visible = system_tools(self.root, req.node, req.agent)
        bindings: dict[str, dict[str, Any]] = {
            server: {"command": sys.executable, "args": [str(folder / "main.py")], "env": control_env,
                     "timeout_ms": 120_000, "exposure": "direct"},
        }
        allowed = [f"mcp__{server}__{tool}" for tool in visible]
        cfg = req.node.agent(req.agent)
        if cfg.kind != "orchestrator":
            for name, pcfg in _plugin_server_configs(self.root, cfg.tools).items():
                if name in bindings:
                    raise McpEnvError(f"MCP binding {name!r} from tools conflicts with an existing binding")
                command, args = _normalize_mcp_command(
                    self.root, pcfg.get("command"), [str(a) for a in pcfg.get("args") or []]
                )
                env = {
                    "PYTHONPATH": str(self.root),
                    **openlca_env,
                    **{k: str(v) for k, v in (pcfg.get("env") or {}).items()},
                }
                bindings[name] = {
                    "command": command,
                    "args": args,
                    "env": env,
                    "timeout_ms": int(pcfg.get("tool_timeout_sec", 60)) * 1000,
                    "exposure": "direct",
                }
        allowed += mcp_permission_tools(self.root, req.node, req.agent)
        return bindings, allowed

    # ---------- launch spec ----------
    def launch_spec(self, req: TurnRequest) -> tuple[SessionLaunchSpec, Path]:
        ws = req.workspace
        node, agent = req.node, req.agent
        cfg = node.agent(agent)
        agent_dir = layout.agent_dir(ws, node.run_path, agent)
        if agent_dir.is_file():
            agent_dir.unlink()
        agent_dir.mkdir(parents=True, exist_ok=True)
        submit_file = agent_dir / "submit.json"  # stable path: a live session keeps its MCP env
        scope = compute_scope(self.root, node, agent, workspace=ws,
                              message_grants=list(req.extra.get("message_grants") or []))
        default_ws = str(self.root / layout.WORKSPACE)
        remap = (lambda g: g.replace(default_ws, str(ws), 1)) if str(ws) != default_ws else (lambda g: g)
        bindings, mcp_allowed = self._mcp_bindings(req, submit_file)
        storage = Path(req.extra.get("storage_dir") or
                       (ws / "tmp/pi-workflow" / req.run_id / req.session_key.replace("/", "__")))
        rejections_path = Path(req.extra.get("rejections_file") or (agent_dir / "submit_rejections.jsonl"))
        scope_env = {
            "WORKFLOW_WORKSPACE_ROOT": str(ws.absolute()),
            "WORKFLOW_DENIED_READ_GLOBS": json.dumps([remap(g) for g in scope.denied_read_globs]),
            "WORKFLOW_READ_GRANTS": json.dumps([remap(g) for g in scope.read_grants]),
            "WORKFLOW_READ_GLOBS": json.dumps([remap(g) for g in scope.read_globs]),
            "WORKFLOW_WRITE_GLOBS": json.dumps([remap(g) for g in scope.write_globs]),
            "WORKFLOW_DENIED_WRITE_GLOBS": json.dumps([remap(g) for g in scope.denied_write_globs]),
            "WORKFLOW_ARTIFACTS_ROOT": str(ws / "artifacts"),
        }
        for binding in bindings.values():
            binding["env"] = {**binding["env"], **scope_env}
        if "pcfbench_ecoinvent" in bindings:
            from backend.workflow.pcfbench_ecoinvent_env import (
                enrich_pcfbench_ecoinvent_binding,
            )

            enrich_pcfbench_ecoinvent_binding(bindings["pcfbench_ecoinvent"], project_root=self.root,
                                              state_file=agent_dir / "pcfbench_ecoinvent_tracker.json")
        check_mcp_env(bindings)
        file_tools = effective_file_tools(node, agent, root=self.root)
        system = req.extra.get("system", "")
        settle = {"node": node.id, "workflow": node.workflow, "agent": agent, "submit_file": str(submit_file),
                  "max_nudges": cfg.max_nudges, "max_turns": cfg.max_turns, "timeout_min": cfg.timeout_min,
                  "max_rejections": cfg.max_rejections,
                  "rejections_file": str(rejections_path),
                  "model_retry_delays_s": model_retry_delays_s(),
                  "require_submit": True,
                  "same_tool_limit": 0 if node.budget.same_tool_limit is None else int(node.budget.same_tool_limit)}
        spec = SessionLaunchSpec(
            run_id=req.run_id,
            workflow=node.workflow,
            node=node.id,
            rev=node.rev,
            agent=agent,
            attempt=req.attempt,
            session_key=f"wf:{req.run_id}:{req.session_key}",
            model_profile=self.model,
            system_sections=[SystemSection(id="workflow_system", content=system, source_hash=_sha(system))],
            turn_context={"engine": "workflow", "workflow": node.workflow, "node": node.id, "rev": node.rev,
                          "attempt": req.attempt, "workspace_root": str(ws.absolute()), "settle": settle},
            knowledge_bindings=[],
            resource_bindings={
                "project_root": str(self.root.resolve()),
                "credentials_dir": str(self.credentials_dir.resolve()),
            },
            mcp_bindings=bindings,
            permission_policy=PermissionPolicy(
                allowed_tools=file_tools + mcp_allowed,
                allowed_read_globs=[remap(g) for g in scope.read_globs],
                allowed_write_globs=[remap(g) for g in scope.write_globs],
                denied_read_globs=[remap(g) for g in scope.denied_read_globs],
                read_grants=[remap(g) for g in scope.read_grants],
                denied_write_globs=[remap(g) for g in scope.denied_write_globs],
                deny_shell=True,
            ),
            session_storage={
                "agent_dir": str((storage / "agent").resolve()),
                "session_file": str((storage / "session.jsonl").resolve()),
            },
        )
        base = self.model
        if cfg.model and cfg.model != getattr(self.model, "profile_id", None):
            from backend.core.runtime.model_profiles import resolve_model_profile

            base = resolve_model_profile(cfg.model, project_root=self.root)  # per-agent model (/plan)
            spec.model_profile = base
        from backend.core.agents.assignment_models import load_default_thinking

        chosen = cfg.thinking or load_default_thinking(self.root) or str(base.parameters.get("thinking") or "")
        if chosen:
            spec.model_profile = ModelProfile(**{**base.__dict__, "parameters": {
                **base.parameters, "thinking": chosen}})
        return spec, submit_file

    # ---------- turn ----------
    def run_turn(self, req: TurnRequest) -> TurnResult:
        # A transport failure may return before the previous SDK/MCP segment has
        # settled. Fence it BEFORE rewriting context or removing its commit. A
        # failed fence must not cause an automatic retry against a still-live turn.
        runtime_key = f"wf:{req.run_id}:{req.session_key}"
        was_live = runtime_key in self.live
        if was_live:
            try:
                fence = self.runtime.request("session.cancel", {"session_key": runtime_key}, timeout=30.0)
                if fence.get("was_active"):
                    # MCP cancellation can settle the SDK before a remote tool has
                    # acknowledged cancellation. Never reuse its mutable context or
                    # commit slot automatically; fail closed for coordinator review.
                    return TurnResult(error="previous turn was still active; automatic retry suppressed", aborted=True)
            except Exception as exc:  # noqa: BLE001
                return TurnResult(error=f"previous turn did not settle: {exc}", aborted=True)
        force_recovered = False
        connection_attempt = 0
        while True:
            events = EventLog(req.workspace).bind(workflow=req.node.workflow, node=req.node.id, rev=req.node.rev,
                                                  agent=req.agent,
                                                  attempt=req.attempt, step=req.step or None)
            spec, submit_file = self.launch_spec(req)
            requires = []
            missing = preflight_mcp_requires(self.root, spec.permission_policy.allowed_tools, spec.mcp_bindings, requires)
            if missing:
                return TurnResult(error=missing, fatal=True, abort_reason=missing)
            recovered = (was_live or force_recovered) and submit_file.is_file()
            if not recovered:
                submit_file.unlink(missing_ok=True)
                control_env = spec.mcp_bindings.get(layout.CONTROL_SERVER, {}).get("env", {})
                if ctx_file := control_env.get("WORKFLOW_CONTROL_CONTEXT"):
                    from harness.tools.harness_control.control import accepted_record

                    accepted_record(Path(ctx_file), req.attempt).unlink(missing_ok=True)
            rejections = submit_file.with_name("submit_rejections.jsonl")
            seen_rejections = _count_lines(rejections)
            payload = {"launch_spec": spec.to_dict()}
            try:
                if spec.session_key in self.live:
                    pass  # Re-entry and transport retries both keep the live history.
                elif Path(spec.session_storage["session_file"]).is_file():
                    self.runtime.request("session.resume", {"session_key": spec.session_key, **payload}, timeout=CREATE_TIMEOUT_S)
                    self.live.add(spec.session_key)
                else:
                    self.runtime.request("session.create", payload, timeout=CREATE_TIMEOUT_S)
                    self.live.add(spec.session_key)
                hashes = {}
                for name in spec.mcp_bindings:
                    path = self.root / layout.TOOLS / name / "harness.yaml"
                    if path.is_file():
                        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
                control_ctx = {}
                ctx_file = (spec.mcp_bindings.get(layout.CONTROL_SERVER) or {}).get("env", {}).get(
                    "WORKFLOW_CONTROL_CONTEXT")
                if ctx_file and Path(ctx_file).is_file():
                    control_ctx = json.loads(Path(ctx_file).read_text(encoding="utf-8"))
                events.emit("session_ready", requires=requires, mcp_v5_sha256=hashes,
                            spec_id=req.node.produces.spec, agent_kind=req.node.kind(req.agent),
                            binding_hash=control_ctx.get("tools_hash"), session_key=spec.session_key,
                            tools=spec.permission_policy.allowed_tools, mcp=sorted(spec.mcp_bindings))
                self.active = spec.session_key
                streamed = self._stream_settle(spec.session_key, req, events)
                try:
                    if recovered:
                        # The previous segment committed before losing its RPC reply.
                        # Consume it once; do not ask the model to dispatch again.
                        result = {"status": "ok", "outcome": {"stop_reason": "stop"}}
                    else:
                        result = self.runtime.request("session.run_turn",
                                                      {"session_key": spec.session_key, "prompt": req.prompt}, timeout=7200.0)
                finally:
                    self.active = None
                    streamed.close()
            except Exception as exc:  # noqa: BLE001 - surface as a turn error
                msg = str(exc)
                # RPC path only. A returned provider Connection error is not an exception
                # and must not be retried here as well as in settle_guard and the flow layer.
                if is_connection_error(msg) and connection_attempt < len(CONNECTION_RETRY_DELAYS_S):
                    if spec.session_key in self.live:
                        try:
                            fence = self.runtime.request(
                                "session.cancel", {"session_key": spec.session_key}, timeout=30.0)
                        except Exception as cancel_exc:  # noqa: BLE001
                            return TurnResult(error=f"previous turn did not settle: {cancel_exc}", aborted=True)
                        if fence.get("was_active"):
                            return TurnResult(
                                error="previous turn was still active; automatic retry suppressed", aborted=True)
                    if submit_file.is_file():
                        if force_recovered:
                            return TurnResult(error=msg, fatal=is_auth_error(msg))
                        force_recovered = True
                        continue
                    getattr(self, "_sleep", time.sleep)(CONNECTION_RETRY_DELAYS_S[connection_attempt])
                    connection_attempt += 1
                    continue
                return TurnResult(error=msg, fatal=is_auth_error(msg))
            outcome = result.get("outcome") if isinstance(result, dict) else None
            outcome = outcome if isinstance(outcome, dict) else {}
            err = str(result.get("message") or outcome.get("error_message") or "")
            status = str(result.get("status") or "ok")
            aborted = str(outcome.get("stop_reason") or "") == "aborted"
            submit = None
            submit_path: Path | None = None
            if submit_file.is_file():
                try:
                    submit = json.loads(submit_file.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    submit = None
                else:
                    submit_path = archive_submit(
                        submit_file.parent, req.attempt, submit, live=submit_file
                    )
            settle = result.get("settle") if isinstance(result, dict) else None
            settle = settle if isinstance(settle, dict) else {}
            for item in settle.get("log") or []:
                if (item.get("kind"), item.get("ts")) in streamed.seen:
                    continue  # already written live (I-31)
                kind = SETTLE_KINDS.get(item.get("kind"), "settle")
                events.emit(kind, detail=item.get("detail"), at=item.get("ts"))
            for line in _read_lines(rejections)[seen_rejections:]:
                events.emit("submit_rejected", by="mcp", **line)
            abort_reason = str(settle.get("abort_reason") or "")
            if not abort_reason and submit is None and err.startswith("MCP 服务未就绪"):
                abort_reason = "mcp_not_ready"  # the agent never had a submit tool; not its fault
            if abort_reason == "too_many_rejections":
                events.emit("too_many_rejections", rejections=int(settle.get("rejections") or 0))
            fatal = submit is None and is_auth_error(err)
            if submit is not None:
                # An accepted submit means the turn succeeded; a provider error it recovered from lives only in the
                # model_retry event (I-32).
                err = ""
            if submit is not None and submit_path is None:
                submit_path = archive_submit(submit_file.parent, req.attempt, submit)
            return TurnResult(submit=submit, submit_path=submit_path, aborted=aborted or bool(abort_reason),
                              error=err if (status != "ok" or err) else "", fatal=fatal,
                              session_id=str(result.get("pi_session_id") or spec.session_key),
                              nudges=int(settle.get("nudges") or 0), abort_reason=abort_reason)

    def _stream_settle(self, session_key: str, req: TurnRequest, events: EventLog) -> _SettleStream:
        """Write settle-guard entries (model_retry, nudge, ...) to the event log as pi-runtime streams them."""
        return _SettleStream(self.runtime, session_key, req, events)

    def _release(self, key: str) -> None:
        try:
            self.runtime.request("session.release", {"session_key": key}, timeout=30.0)
        except Exception:  # noqa: BLE001
            pass
        self.live.discard(key)

    def cancel(self) -> None:
        """Abort the agent turn in progress (session.cancel -> pi session.abort)."""
        key = self.active
        if key:
            self.runtime.request("session.cancel", {"session_key": key}, timeout=30.0)

    def release_all(self) -> None:
        for key in list(self.live):
            self._release(key)

    # ---------- preflight ----------
    PREFLIGHT_RETRY_DELAYS_S = (10, 30)

    def preflight(self, workspace: Path, models: list[str] | None = None) -> str | None:
        """Model preflight for the default model and every distinct per-agent model, each with retries for
        transient network errors (I-29). Returns the first error (prefixed with the model) or None."""
        targets: list[ModelProfile] = [self.model]
        for ref in models or []:
            if ref and ref != getattr(self.model, "profile_id", None) and ref not in [t.profile_id for t in targets]:
                try:
                    from backend.core.runtime.model_profiles import (
                        resolve_model_profile,
                    )

                    targets.append(resolve_model_profile(ref, project_root=self.root))
                except Exception as exc:  # noqa: BLE001
                    return f"{ref}：无法解析模型配置：{exc}"
        for profile in targets:
            err = self._preflight_once(workspace, attempt=1, model=profile)
            for n, wait in enumerate(self.PREFLIGHT_RETRY_DELAYS_S, start=2):
                if err is None or not is_transient_error(err):
                    break
                getattr(self, "_sleep", time.sleep)(wait)
                err = self._preflight_once(workspace, attempt=n, model=profile)
            if err:
                return f"{profile.profile_id}：{err}" if len(targets) > 1 else err
        return None

    def _preflight_once(self, workspace: Path, attempt: int = 1, model: ModelProfile | None = None) -> str | None:
        """One tiny no-tool turn."""
        events = EventLog(workspace)
        key = f"wf:preflight:{uuid.uuid4().hex[:8]}"
        storage = workspace / "tmp" / "pi-workflow" / "preflight"
        spec = SessionLaunchSpec(
            run_id="preflight", workflow="preflight", node="preflight", rev=0, agent="preflight", attempt=1,
            session_key=key,
            model_profile=model or self.model,
            system_sections=[SystemSection(id="workflow_system", content="只回复 OK。", source_hash="")],
            turn_context={}, knowledge_bindings=[],
            resource_bindings={"project_root": str(self.root.resolve()),
                               "credentials_dir": str(self.credentials_dir.resolve())},
            mcp_bindings={},
            permission_policy=PermissionPolicy(allowed_tools=[], allowed_read_globs=[], allowed_write_globs=[]),
            session_storage={"agent_dir": str((storage / "agent").resolve()),
                             "session_file": str((storage / f"{key[-8:]}.jsonl").resolve())},
        )
        try:
            self.runtime.request("session.create", {"launch_spec": spec.to_dict()}, timeout=120.0)
            result = self.runtime.request("session.run_turn", {"session_key": key, "prompt": "OK?"}, timeout=180.0)
        except Exception as exc:  # noqa: BLE001
            msg = explain_model_error(str(exc))
            events.emit("model_preflight", ok=False, model=(model or self.model).profile_id, error=msg[:300], attempt=attempt)
            return msg
        finally:
            self._release(key)
        outcome = result.get("outcome") if isinstance(result, dict) else {}
        err = str((result or {}).get("message") or (outcome or {}).get("error_message") or "")
        ok = (result or {}).get("status", "ok") == "ok" and not err
        err = explain_model_error(err) if err else err
        events.emit("model_preflight", ok=ok, model=(model or self.model).profile_id, error=err[:300], attempt=attempt)
        return None if ok else (err or "model preflight failed")


# pi-runtime waits up to 90 s for MCP tools and retries create once: stay above 2 x 90 s so its own
# "MCP 服务未就绪" error (node reason mcp_not_ready) arrives instead of a client timeout (I-30).
CREATE_TIMEOUT_S = 240.0


SETTLE_KINDS = {"nudge": "nudge", "rejected_retry": "rejected_retry", "no_submit": "no_submit",
                "abort": "turn_aborted", "model_retry": "model_retry"}


ACTIVITY_KINDS = {"text": "assistant_text", "tool_call": "tool_call", "tool_result": "tool_result"}
ACTIVITY_FIELDS = ("tool", "tool_call_id", "args", "summary", "is_error", "handoff", "duration_ms")


class _SettleStream:
    """Event-handler registration for one turn; ``seen`` holds (kind, ts) already written."""

    def __init__(self, runtime: Any, session_key: str, req: TurnRequest, events: EventLog) -> None:
        self.runtime, self.seen = runtime, set()
        self._add = getattr(runtime, "add_event_handler", None)

        def handler(name: str, data: dict) -> None:
            if name != "turn.event" or data.get("session_key") != session_key:
                return
            if data.get("kind") in ACTIVITY_KINDS:  # #1: session activity from pi-runtime activity.ts
                events.emit(ACTIVITY_KINDS[data["kind"]], **{k: data[k] for k in ACTIVITY_FIELDS if k in data})
                return
            if data.get("kind") != "settle":
                return
            kind = str(data.get("settle_kind") or "")
            self.seen.add((kind, data.get("ts")))
            payload = {"detail": data.get("detail"), "at": data.get("ts")}
            if data.get("phase"):
                payload["phase"] = data["phase"]
            events.emit(SETTLE_KINDS.get(kind, "settle"), **payload)

        self._handler = handler
        if self._add:
            self._add(handler)

    def close(self) -> None:
        remove = getattr(self.runtime, "remove_event_handler", None)
        if self._add and remove:
            remove(self._handler)


class McpEnvError(ValueError):
    pass


def check_mcp_env(bindings: dict[str, dict[str, Any]]) -> None:
    """pi resolves MCP env values: "$NAME"/"${NAME}" are env references and a leading "!" runs a shell command.
    A value like that would silently keep the server from starting, so refuse it up front (I-30)."""
    for name, binding in bindings.items():
        for key, value in (binding.get("env") or {}).items():
            text = str(value)
            if "$" in text or text.startswith("!"):
                raise McpEnvError(f"MCP {name} env {key} contains '$' or starts with '!' "
                                  f"(pi would resolve it as a template/command): {text[:80]}")


TRANSIENT_RE = re.compile(
    r"connection error|ECONNRESET|ECONNREFUSED|ETIMEDOUT|EAI_AGAIN|socket hang up|fetch failed|timed? ?out|"
    r"\b50[234]\b|service unavailable|overloaded",
    re.I,
)


# Model request retries (Q11): code default, overridable by .env / environment; never in harness YAML.
MODEL_RETRY_DELAYS_S = (10, 30, 60)


def model_retry_delays_s() -> list[int]:
    """Waits (s) between retries of a failed model request; PI_MODEL_RETRY_DELAYS_S="10,30,60" overrides."""
    raw = os.environ.get("PI_MODEL_RETRY_DELAYS_S")
    if raw is None:
        try:
            from backend.settings import parse_env_file
            from backend.workflow import config as _cfg
            raw = parse_env_file(_cfg.ENV_FILE).get("PI_MODEL_RETRY_DELAYS_S")
        except Exception:  # noqa: BLE001
            raw = None
    if raw:
        try:
            vals = [int(float(x)) for x in raw.split(",") if x.strip()]
            if vals and all(v >= 0 for v in vals):
                return vals
        except ValueError:
            pass
    return list(MODEL_RETRY_DELAYS_S)


def is_transient_error(text: str) -> bool:
    """Network blips and 502/503/504 are retried; auth errors and everything else fail at once."""
    return bool(text) and not is_auth_error(text) and bool(TRANSIENT_RE.search(text))


def explain_model_error(err: str) -> str:
    """Prefix provider throttling/outage errors with a clear Chinese explanation."""
    text = err or ""
    if re.search(r"\b429\b|rate.?limit|too many requests", text, re.I):
        return f"模型服务限流（HTTP 429）：请稍后重试或换一个模型。原始错误：{text}"
    if re.search(r"\b503\b|service unavailable|overloaded", text, re.I):
        return f"模型服务暂不可用（HTTP 503）：服务方过载或维护，请稍后重试或换一个模型。原始错误：{text}"
    return text


def _count_lines(path: Path) -> int:
    return len(_read_lines(path))


def _read_lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            out.append({k: v for k, v in item.items() if k not in ("node", "agent", "attempt")})
    return out
