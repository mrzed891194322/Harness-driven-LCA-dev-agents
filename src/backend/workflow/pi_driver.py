"""AgentDriver backed by the project's pi-runtime (pi-coding-agent 1.3.0).

Per agent turn: build a SessionLaunchSpec (system prompt, explicit tools, MCP via the runtime's
createMcpExtension with direct exposure + bindExtensions + readiness check, PathGuard scopes
from v5.access), create or resume the session, run the user prompt, read the submit file.
pi auto-load is off in the runtime (noContextFiles, no skills/templates, project agentDir).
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

import yaml

from backend.core.contracts.session_launch_spec import (
    ModelProfile,
    PermissionPolicy,
    SessionLaunchSpec,
    SystemSection,
)
from backend.workflow import layout
from backend.workflow.access import compute_scope, work_tools
from backend.workflow.config import DEFAULT_MAX_NUDGES, DEFAULT_MAX_REJECTIONS, load_spec
from backend.workflow.submit_archive import archive_submit
from backend.workflow.connection_errors import is_auth_error, is_connection_error
from backend.workflow.events import EventLog
from backend.workflow.turn import TurnRequest, TurnResult

FILE_TOOLS_EXEC = ["read", "ls", "grep", "find", "write", "edit"]
FILE_TOOLS_REVIEW = ["read", "ls", "grep", "find", "write"]
FILE_TOOLS_READ = ["read", "ls", "grep", "find"]

ENV_DATABASE_NAME_MISSING = "env_database_name_missing"

_EXTRA_PATH_KEYS = {
    "WORKFLOW_SPEC_BINDING_FILE": ("spec_binding_path", "spec_binding_file"),
    "WORKFLOW_WORK_CONTEXT": ("work_context_path", "work_context_file"),
    "WORKFLOW_SUBMIT_CONTEXT": "submit_context_file",
    "WORKFLOW_REJECTIONS_FILE": "rejections_file",
}


def _extra_path(req: TurnRequest, *keys: str) -> Path | None:
    for key in keys:
        val = req.extra.get(key)
        if val is None:
            continue
        if isinstance(val, Path):
            return val
        if isinstance(val, str) and val.strip():
            return Path(val)
    return None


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


def _resolve_mcp_require_value(root: Path, env_key: str, config_key: str) -> str | None:
    text = os.environ.get(env_key, "").strip()
    if text:
        return text
    if config_key:
        from backend.settings import load_flat

        flat = load_flat(root)
        text = str(flat.get(env_key) or "").strip()
        if text:
            return text
    return None


def preflight_mcp_requires(root: Path, allowed_tools: list[str], bindings=None, audit=None) -> str | None:
    """§3.11: visible tools intersecting ``needed_by`` require configured env values."""
    from harness.tools.mcp.config import load_v5_contract

    visible = _visible_mcp_tool_names(allowed_tools)
    for server, tool_names in visible.items():
        cfg_path = root / layout.TOOLS_MCP / server / "v5.yaml"
        if not cfg_path.is_file():
            continue
        contract = load_v5_contract(cfg_path)
        for req in contract.requires:
            if not req.env:
                continue
            if req.kind == "file":
                env = ((bindings or {}).get(server) or {}).get("env") or {}
                value = env.get(req.env)
                ok = bool(value and Path(value).is_file())
                if audit is not None:
                    audit.append({"server": server, "env": req.env, "kind": req.kind, "ok": ok})
                if not ok:
                    return f"missing_host_file: {req.env}"
                continue
            needed = set(req.needed_by) & tool_names
            if not needed:
                continue
            ok = bool(_resolve_mcp_require_value(root, req.env, req.config))
            if audit is not None:
                audit.append({"server": server, "env": req.env, "kind": req.kind, "ok": ok})
            if not ok:
                return ENV_DATABASE_NAME_MISSING
    return None


def mcp_permission_tools(root: Path, node, agent: str) -> list[str]:
    """MCP tool ids granted to this agent, excluding submit.

    Verdict agents with no ``mcp_allow`` keep the server's ``readonly_tools``.
    An explicit ``mcp_allow`` list is used as written for every role.
    """
    spec = node.agents[agent]
    allowed: list[str] = []
    for name in spec.tools.mcp:
        if name == "harness_work":
            continue
        cfg_path = root / layout.TOOLS_MCP / name / "v5.yaml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        whitelist = spec.tools.mcp_allow.get(name)
        if node.kind(agent) == "verdict" and not whitelist and cfg.get("readonly_tools"):
            whitelist = list(cfg["readonly_tools"])
        if whitelist:
            allowed += [f"mcp__{name}__{t}" for t in whitelist if t not in (cfg.get("deny_tools") or [])]
        elif cfg.get("deny_tools"):
            allowed += [f"mcp__{name}__{t}" for t in (cfg.get("readonly_tools") or [])]
            allowed += [f"mcp__{name}__{t}" for t in (cfg.get("write_tools") or [])]
        else:
            allowed.append(f"mcp__{name}__*")
    return allowed


def effective_file_tools(node, agent: str, *, root: Path | None = None) -> list[str]:
    """File tools from access.write.produces, deliver.submit kind, and results-form agents."""
    if node.is_writer(agent):
        return list(FILE_TOOLS_EXEC)
    if node.kind(agent) == "verdict":
        return list(FILE_TOOLS_REVIEW)
    if root is not None:
        try:
            if node.spec_binding(root, agent).form == "results":
                return ["read", "ls", "grep", "find", "write", "edit"]
        except Exception:  # noqa: BLE001
            pass
    return list(FILE_TOOLS_READ)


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
        submit_env: dict[str, str] = {
            "WORKFLOW_REPO_ROOT": str(self.root.resolve()),
            "WORKFLOW_SUBMIT_FILE": str(submit_file),
            "PYTHONPATH": os.pathsep.join(map(str, (self.root, self.root / "src"))),
        }
        for env_key, extra_keys in _EXTRA_PATH_KEYS.items():
            keys = (extra_keys,) if isinstance(extra_keys, str) else extra_keys
            path = _extra_path(req, *keys)
            if path is not None:
                submit_env[env_key] = str(path)
        bindings: dict[str, dict[str, Any]] = {}
        allowed: list[str] = []
        kind = req.node.kind(req.agent)
        if layout.work_server() == "harness_work":
            from harness.tools.mcp.config import load_v5_contract
            from harness.tools.shared.spec_runtime.binding import binding_document
            from harness.tools.shared.spec_runtime.work_context import build_work_context

            folder = self.root / layout.TOOLS_MCP / "harness_work"
            contract = load_v5_contract(folder / "v5.yaml")
            visible = work_tools(self.root, req.node, req.agent, contract)
            storage = req.workspace / "tmp/pi-workflow" / req.run_id / req.session_key
            storage.mkdir(parents=True, exist_ok=True)
            binding_path = Path(submit_env.get("WORKFLOW_SPEC_BINDING_FILE", storage / "spec_binding.json"))
            context_path = Path(submit_env.get("WORKFLOW_WORK_CONTEXT", storage / "work_context.json"))
            if "WORKFLOW_SPEC_BINDING_FILE" not in submit_env:
                doc = binding_document(self.root, req.node, req.agent)
                binding_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            if "WORKFLOW_WORK_CONTEXT" in submit_env:
                context = json.loads(context_path.read_text(encoding="utf-8"))
            else:
                doc = json.loads(binding_path.read_text(encoding="utf-8"))
                context = build_work_context(self.root, req.workspace, req.node, req.agent, specs={},
                                             round_no=req.attempt, binding_doc=doc)
            context["visible_work_tools"] = visible
            context_path.write_text(json.dumps(context, ensure_ascii=False), encoding="utf-8")
            submit_env.update(WORKFLOW_SPEC_BINDING_FILE=str(binding_path), WORKFLOW_WORK_CONTEXT=str(context_path),
                              WORKFLOW_SUBMIT_CONTEXT=str(context_path),
                              WORKFLOW_REJECTIONS_FILE=str(_extra_path(req, "rejections_file") or
                                                           submit_file.with_name("submit_rejections.jsonl")),
                              WORKFLOW_RENDER_EVENTS_FILE=str(storage / "render_events.jsonl"))
            bindings["harness_work"] = {"command": sys.executable, "args": [str(folder / "main.py")],
                                        "env": submit_env, "timeout_ms": 60_000, "exposure": "direct"}
            req.extra["harness_work_bound"] = True
            allowed.extend(f"mcp__harness_work__{tool}" for tool in visible)
        elif kind is not None:
            bindings["submit"] = {
                "command": sys.executable,
                "args": [str(self.root / "harness/tools/mcp/submit/main.py")],
                "env": submit_env,
                "timeout_ms": 60_000,
                "exposure": "direct",
            }
            allowed.append("mcp__submit__submit")
        agent = req.node.agents[req.agent]
        for name in agent.tools.mcp:
            if name == "harness_work":
                continue
            cfg_path = self.root / layout.TOOLS_MCP / name / "v5.yaml"
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            args = [str(a) for a in cfg.get("args") or []]
            command = cfg.get("command")
            if command == "uv" and args[:2] == ["run", "python"]:
                command, args = sys.executable, [str(self.root / args[2]), *args[3:]]
            env = {
                "PYTHONPATH": str(self.root),
                **openlca_env,
                **{k: str(v) for k, v in (cfg.get("env") or {}).items()},
            }
            bindings[name] = {"command": command, "args": args, "env": env,
                              "timeout_ms": int(cfg.get("tool_timeout_sec", 60)) * 1000, "exposure": "direct"}
        allowed += mcp_permission_tools(self.root, req.node, req.agent)
        return bindings, allowed

    # ---------- launch spec ----------
    def launch_spec(self, req: TurnRequest) -> tuple[SessionLaunchSpec, Path]:
        ws = req.workspace
        node_dir = layout.node_dir(ws, req.node.run_key)
        agent_dir = node_dir / req.agent
        # Agent node dirs hold submit.json / notes; never leave a file at this path (smoke: reviewer wrote "notes").
        if agent_dir.is_file():
            agent_dir.unlink()
        agent_dir.mkdir(parents=True, exist_ok=True)
        submit_file = agent_dir / "submit.json"  # stable path: a live session keeps its MCP env
        agent_access = req.node.agents[req.agent].definition.access
        scope = compute_scope(self.root, req.node, req.agent, agent_access, workspace=ws)
        # compute_scope uses root/workspace; remap if the runner uses another workspace
        default_ws = str(self.root / layout.WORKSPACE)
        remap = (lambda g: g.replace(default_ws, str(ws), 1)) if str(ws) != default_ws else (lambda g: g)
        bindings, mcp_allowed = self._mcp_bindings(req, submit_file)
        from backend.workflow.config import DEFAULT_MAX_TURNS
        deliver = req.node.agents[req.agent].definition.deliver
        kind = req.node.kind(req.agent)
        if "submit" in bindings:
            mcp_kind = "verdict" if kind == "verdict" else "artifact"
            bindings["submit"]["env"]["WORKFLOW_SUBMIT_KIND"] = mcp_kind
        storage = ws / "tmp" / "pi-workflow" / req.run_id / req.session_key
        rejections_path = _extra_path(req, "rejections_file") or (agent_dir / "submit_rejections.jsonl")
        if "submit" in bindings:
            if "WORKFLOW_REJECTIONS_FILE" not in bindings["submit"]["env"]:
                bindings["submit"]["env"]["WORKFLOW_REJECTIONS_FILE"] = str(rejections_path)
            if "WORKFLOW_SUBMIT_CONTEXT" not in bindings["submit"]["env"]:
                context = req.extra.get("submit_context")
                if context is None:
                    art_root = layout.artifacts_root_for_submit(ws, req.node)
                    context = {
                        "kind": kind or "assistant",
                        "artifacts_root": str(art_root),
                        "produces": [
                            {
                                "path": str(layout.produce_target(ws, req.node, p.path)),
                                "schema": load_spec(self.root, p.spec).schema_,
                            }
                            for p in req.node.produces
                        ]
                        if kind == "artifact"
                        else [],
                        "redo_targets": {},
                        "executor_last": None,
                    }
                context_file = storage / "submit_context.json"
                context_file.parent.mkdir(parents=True, exist_ok=True)
                context_file.write_text(json.dumps(context, ensure_ascii=False), encoding="utf-8")
                bindings["submit"]["env"]["WORKFLOW_SUBMIT_CONTEXT"] = str(context_file)
                if "WORKFLOW_WORK_CONTEXT" not in bindings["submit"]["env"]:
                    bindings["submit"]["env"]["WORKFLOW_WORK_CONTEXT"] = str(context_file)
        art_root = layout.artifacts_root_for_submit(ws, req.node)
        scope_env = {
            "WORKFLOW_WORKSPACE_ROOT": str(ws.absolute()),
            "WORKFLOW_DENIED_READ_GLOBS": json.dumps([remap(g) for g in scope.denied_read_globs]),
            "WORKFLOW_RESULT_READ_GRANTS": json.dumps([remap(g) for g in scope.result_read_grants]),
            "WORKFLOW_READ_GLOBS": json.dumps([remap(g) for g in scope.read_globs]),
            "WORKFLOW_WRITE_GLOBS": json.dumps([remap(g) for g in scope.write_globs]),
            "WORKFLOW_DENIED_WRITE_GLOBS": json.dumps([remap(g) for g in scope.denied_write_globs]),
            "WORKFLOW_ARTIFACTS_ROOT": str(art_root),
        }
        for name, binding in bindings.items():
            if name != "submit":
                binding["env"] = {**binding["env"], **scope_env}
        if "pcfbench_ecoinvent" in bindings:
            from backend.workflow.pcfbench_ecoinvent_env import enrich_pcfbench_ecoinvent_binding

            state_file = agent_dir / "pcfbench_ecoinvent_tracker.json"
            enrich_pcfbench_ecoinvent_binding(
                bindings["pcfbench_ecoinvent"],
                project_root=self.root,
                state_file=state_file,
            )
        check_mcp_env(bindings)
        # Writers get exec tools; verdict gets notes write; primary non-writer (orch) read-only.
        file_tools = effective_file_tools(req.node, req.agent, root=self.root)
        system = req.extra.get("system", "")
        max_turns = req.node.agents[req.agent].max_turns or (deliver.max_turns if deliver else DEFAULT_MAX_TURNS)
        timeout_min = deliver.timeout_min if deliver else 120.0
        max_nudges = deliver.max_nudges if deliver else DEFAULT_MAX_NUDGES
        max_rejections = deliver.max_rejections if deliver else DEFAULT_MAX_REJECTIONS
        same_tool_limit = req.node.flow.same_tool_limit
        settle = {"node": req.node.id, "agent": req.agent, "submit_file": str(submit_file),
                  "max_nudges": max_nudges, "max_turns": max_turns, "timeout_min": timeout_min,
                  "max_rejections": max_rejections,
                  "rejections_file": str(rejections_path),
                  "model_retry_delays_s": model_retry_delays_s(),
                  "require_submit": kind is not None or "harness_work" in bindings,
                  "same_tool_limit": 0 if same_tool_limit is None else int(same_tool_limit)}
        # T2/T3 01 and 04 only. Turn 100 may end on a natural stop; toolUse still aborts.
        # T1 keeps the inclusive max_turns abort.
        if req.node.id in _T2_T3_TERMINAL_TURN_NODES:
            settle["max_turns_allow_terminal_turn"] = True
        if kind == "verdict" and req.attempt > 1:
            settle["nudge_text"] = (
                f"复审回合：上轮 verdict 不算本回合交付；请重读当前产物后再次调用 {layout.submit_tool()}。"
            )
        read_globs = [remap(g) for g in scope.read_globs]
        if not layout.node_uses_run_deliverables(req.node):
            read_globs.append(str(self.root / layout.RULES_GLOBAL) + "/**")
        spec = SessionLaunchSpec(
            run_id=req.run_id,
            node=req.node.id,
            rev=req.node.rev,
            agent=req.agent,
            attempt=req.attempt,
            session_key=f"wf:{req.run_id}:{req.session_key}",
            model_profile=self.model,
            system_sections=[SystemSection(id="workflow_system", content=system, source_hash=_sha(system))],
            turn_context={"engine": "workflow", "node": req.node.id, "rev": req.node.rev, "attempt": req.attempt,
                          "workspace_root": str(ws.absolute()),
                          "settle": settle},
            knowledge_bindings=[],
            resource_bindings={
                "project_root": str(self.root.resolve()),
                "credentials_dir": str(self.credentials_dir.resolve()),
            },
            mcp_bindings=bindings,
            permission_policy=PermissionPolicy(
                allowed_tools=file_tools + mcp_allowed,
                allowed_read_globs=read_globs,
                allowed_write_globs=[remap(g) for g in scope.write_globs],
                denied_read_globs=[remap(g) for g in scope.denied_read_globs],
                result_read_grants=[remap(g) for g in scope.result_read_grants],
                denied_write_globs=[remap(g) for g in scope.denied_write_globs],
                deny_shell=True,
            ),
            session_storage={
                "agent_dir": str((storage / "agent").resolve()),
                "session_file": str((storage / "session.jsonl").resolve()),
            },
        )
        agent = req.node.agents[req.agent]
        base = self.model
        if agent.model and agent.model != getattr(self.model, "profile_id", None):
            from backend.core.runtime.model_profiles import resolve_model_profile

            base = resolve_model_profile(agent.model, project_root=self.root)  # per-agent model (/plan)
            spec.model_profile = base
        from backend.core.agents.assignment_models import load_default_thinking

        chosen = agent.thinking or load_default_thinking(self.root) or str(base.parameters.get("thinking") or "")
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
            events = EventLog(req.workspace).bind(node=req.node.id, rev=req.node.rev, agent=req.agent,
                                                  attempt=req.attempt, step=req.step or None)
            spec, submit_file = self.launch_spec(req)
            requires = []
            missing = preflight_mcp_requires(self.root, spec.permission_policy.allowed_tools, spec.mcp_bindings, requires)
            if missing:
                events.emit("env_config_error", code=missing)
                return TurnResult(error=missing, fatal=True, abort_reason=missing)
            recovered = (was_live or force_recovered) and submit_file.is_file()
            if not recovered:
                submit_file.unlink(missing_ok=True)
                work_env = spec.mcp_bindings.get("harness_work", {}).get("env", {})
                if bind_file := work_env.get("WORKFLOW_SPEC_BINDING_FILE"):
                    from harness.tools.shared.spec_runtime.submit_tool import accepted_record

                    accepted_record(Path(bind_file), req.attempt).unlink(missing_ok=True)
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
                    path = self.root / layout.TOOLS_MCP / name / "v5.yaml"
                    if path.is_file():
                        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
                work = spec.mcp_bindings.get("harness_work") or spec.mcp_bindings.get("submit") or {}
                path = work.get("env", {}).get("WORKFLOW_SPEC_BINDING_FILE")
                if path:
                    doc = json.loads(Path(path).read_text(encoding="utf-8"))
                else:
                    from harness.tools.shared.spec_runtime.binding import binding_document

                    doc = binding_document(self.root, req.node, req.agent)
                events.emit("session_ready", requires=requires, mcp_v5_sha256=hashes,
                            spec_id=doc.get("spec", {}).get("id"), form=doc.get("spec", {}).get("form"),
                            binding_hash=doc.get("binding_hash"), session_key=spec.session_key, tools=spec.permission_policy.allowed_tools,
                            mcp=sorted(spec.mcp_bindings))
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
                    from backend.core.runtime.model_profiles import resolve_model_profile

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
            run_id="preflight", node="preflight", rev=0, agent="executor", attempt=1, session_key=key,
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


# Per dispatch, not shared across nodes. T1 is intentionally absent.
_T2_T3_TERMINAL_TURN_NODES = frozenset({
    "lci-triage-01",
    "lci-triage-04",
    "lci-mapping-01",
    "lci-mapping-04",
})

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
