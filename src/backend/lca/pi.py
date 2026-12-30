"""Build an exact Pi tool allowlist from a frozen LCA assignment."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
from pathlib import Path

from backend.core.agents.assignment_models import (
    load_default_model,
    load_default_thinking,
)
from backend.core.contracts.session_launch_spec import (
    McpBinding,
    PermissionPolicy,
    SessionLaunchSpec,
    SystemSection,
)
from backend.core.runtime.model_profiles import resolve_model_profile
from backend.pi_client.process import shared_runtime
from backend.settings import load_flat
from harness.tools._adapter import load_plugin
from harness.tools.shared.control_openlca import system_receipts

from . import calculations, mapping_receipts, output_evidence, tool_groups
from .control import Control, readable_sources, source_catalog
from .storage import atomic_json, safe_id


def business_bindings(root: Path, tools: list[str]) -> dict[str, McpBinding]:
    """Register exact read grants and the separately authorized system creation."""
    bindings: dict[str, McpBinding] = {}
    servers = {}
    for tool in tools:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+", tool) or "__" in tool:
            raise ValueError(f"无效工具名 {tool!r}，应为 server.tool")
        name, operation = tool.split(".")
        if name == "harness_control":
            raise ValueError("不能通过业务工具声明系统权限。")
        if name not in servers:
            bases = [
                d
                for d in (root, root / ".local")
                if (d / "harness/tools" / name).is_dir()
            ]
            if len(bases) != 1:
                raise ValueError(f"工具包 {name} 缺失或同名冲突。")
            folder = bases[0] / "harness/tools" / name
            if folder.resolve() != folder.absolute():
                raise ValueError(f"工具包 {name} 路径不合法。")
            plugin = load_plugin(bases[0], name)
            server = next((s for s in plugin.mcp_servers if s.name == name), None)
            if server is None:
                raise ValueError(f"未找到同名 MCP 服务 {name}")
            servers[name] = server
            cmd, args = server.command, list(server.args)
            if cmd == "uv" and args[:2] == ["run", "python"] and len(args) >= 3:
                cmd, args = sys.executable, [str((root / args[2]).resolve()), *args[3:]]
                if not Path(args[0]).is_file():
                    raise ValueError(f"找不到 {name} 的 Python 入口。")
            env = {"PYTHONPATH": str(root), **server.env}
            if name == "control_openlca":
                # Database queries do not need access to local import journals.
                env.update(WORKFLOW_READ_GLOBS="[]", WORKFLOW_WRITE_GLOBS="[]")
                settings = load_flat(root) if (root / "config.toml").is_file() else {}
                env.update(
                    {
                        k: str(v)
                        for k, v in {**settings, **os.environ}.items()
                        if k.startswith("OPENLCA_")
                    }
                )
            if any(v.startswith("!") or "$" in v for v in env.values()):
                raise ValueError(f"{name} 环境包含未解析的动态值。")
            bindings[name] = {
                "command": cmd,
                "args": args,
                "env": env,
                "timeout_ms": server.timeout_ms,
                "exposure": "direct",
            }
        p = servers[name].permissions
        if (
            tool == "control_openlca.create_system"
            and operation in p.write_tools
            and operation not in p.deny_tools
        ):
            # Installing a node alone cannot grant database writes. A local
            # operator additionally scopes this session to one reference process.
            approved = os.environ.get("HARNESS_CREATE_SYSTEM_PROCESS", "")
            try:
                if not approved or str(uuid.UUID(approved)) != approved:
                    raise ValueError
            except ValueError:
                raise ValueError(
                    "创建产品系统须单独指定本机授权的参考过程 UUID。"
                ) from None
            bindings[name].setdefault("env", {})["HARNESS_CREATE_SYSTEM_PROCESS"] = (
                approved
            )
            continue
        if (
            operation not in p.readonly_tools
            or operation in p.write_tools
            or operation in p.deny_tools
        ):
            raise ValueError(f"未获准使用只读操作 {tool}")
    return bindings


def launch_spec(
    root: Path, control: Control, agent_dir: Path, session_file: Path, attempt: int
) -> SessionLaunchSpec:
    spec, actor = control.spec, control.actor
    cfg = spec["agents"][actor]
    profile = resolve_model_profile(
        cfg.get("model") or load_default_model(root), project_root=root
    )
    if not profile.provider or not profile.model_id:
        raise ValueError("请在设置中配置模型并选择模型。")
    if chosen := cfg.get("thinking") or load_default_thinking(root):
        profile.parameters["thinking"] = chosen

    actions = list(control.tools)
    for source in readable_sources(spec):
        expected = control.project.path / "sources" / safe_id(source["id"]) / "raw"
        if (
            not control.project.workspace
            or not spec.get("workspace")
            or Path(source["path"]) != expected
            or expected.resolve() != expected
            or not expected.is_file()
        ):
            raise ValueError("仅可授权当前工作区中已选资料的副本。")
    policies = [
        *(f"mcp__harness_control__{action}" for action in actions),
        *("mcp__" + tool.replace(".", "__") for tool in cfg.get("tools", [])),
    ]
    services = cfg.get("tools", [])
    routes = {}
    if cfg.get("grouped"):
        routes = tool_groups.registered(cfg, control.tools)
        policies = list(routes.values())
        services = [x for x in services if not x.startswith("file_reader.")]
        if "mcp__file_reader__read" in routes:
            services = [*services, "file_reader.read"]
    bindings = business_bindings(root, services)
    if "calculation" in bindings:
        folder = calculations.directory(control.project, spec["run_id"])
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        calc = bindings["calculation"]
        env = {**calc.get("env", {}), "LCA_CALC_DIR": str(folder), "LCA_CALC_DRAFT": ""}
        if (
            spec.get("workspace")
            and spec.get("schema", {}).get("x-lca-row-calculation")
            and (cfg.get("controls") is None or "read" in cfg["controls"])
        ):
            env["PYTHONPATH"] = os.pathsep.join([str(root / "src"), str(root)])
            env["LCA_CALC_DRAFT"] = json.dumps(
                dict(
                    root=str(root),
                    project=control.project.path.name,
                    run=spec["run_id"],
                    key=spec["key"],
                    owner=spec["owner"],
                )
            )
        calc["env"] = env
    if {
        "control_openlca.solve_system",
        "control_openlca.read_system_result",
        "control_openlca.create_system",
    }.intersection(cfg.get("tools", [])):
        folder = output_evidence.directory(control.project, spec["run_id"])
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        olca = bindings["control_openlca"]
        olca["env"] = {**olca.get("env", {}), "HARNESS_SYSTEM_DIR": str(folder)}
    if "control_openlca.inspect_provider" in cfg.get("tools", []):
        provider_dir = mapping_receipts.directory(control.project, spec["run_id"])
        provider_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        olca = bindings["control_openlca"]
        olca["env"] = {**olca.get("env", {}), "HARNESS_PROVIDER_DIR": str(provider_dir)}
    if "file_reader" in bindings:
        manifest = control.turn / "reader.json"
        entries = [
            {k: s[k] for k in ("id", "alias", "name", "sha256")}
            for s in source_catalog(spec)
            if routes or s["id"] != (spec.get("annotations") or {}).get("id")
        ]
        extra = {}
        if routes:
            # Detect by header, never by file extension. The reader checks the hash again.
            for entry, source in zip(entries, readable_sources(spec), strict=True):
                with Path(source["path"]).open("rb") as stream:
                    entry["pdf"] = b"%PDF-" in stream.read(1024)
                entry["note"] = source.get("note", "")
            extra = {
                "unified": True,
                "pdf_ops": [
                    op.split(".")[1]
                    for op in cfg.get("tools", [])
                    if op.startswith("file_reader.pdf_")
                ],
            }
        atomic_json(
            manifest,
            {"workspace": str(control.project.path), "sources": entries, **extra},
        )
        reader = bindings["file_reader"]
        reader["env"] = {
            **reader.get("env", {}),
            "LCA_READER_MANIFEST": str(manifest),
            "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
        }
    context = control.turn / "context.json"
    atomic_json(context, {"root": str(root), "actor": actor, "spec": spec})
    bindings["harness_control"] = {
        "command": sys.executable,
        "args": ["-m", "backend.lca.control"],
        "env": {
            "LCA_TURN_CONTEXT": str(context),
            "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
        },
        "timeout_ms": 120000,
        "exposure": "direct",
    }
    if "build_model" in actions:
        ctl = bindings["harness_control"]
        env = bindings.get("control_openlca", {}).get("env", {})
        ctl["env"].update(
            {k: env[k] for k in ("OPENLCA_IPC_HOST", "OPENLCA_IPC_PORT") if k in env}
        )
        ctl["env"]["HARNESS_MODEL_COPY"] = os.environ.get("HARNESS_MODEL_COPY", "")
        ctl["timeout_ms"] = 900000
    if cfg.get("grouped") and not any(
        key.startswith("mcp__harness_control__") for key in routes
    ):
        bindings.pop("harness_control", None)
    prefix = "workflow." if cfg.get("grouped") else ""
    handoffs = "、".join(
        prefix + k for k in ("send", "deliver", "pause") if k in actions
    )
    policy = {
        "node": spec["node_id"],
        "agent": actor,
        "submit_file": str(control.submission),
        "rejections_file": str(control.rejections),
        "max_nudges": 2,
        "max_turns": 80,
        "timeout_min": 60,
        "max_rejections": 6,
        "require_submit": True,
        "nudge_text": f"本轮尚无接收回执，可用的结束操作为  {handoffs}。",
        "budget_hint": f"可用的结束操作为 {handoffs}。",
        "same_tool_limit": 4,
    }
    prompt = cfg["prompt"]
    return SessionLaunchSpec(
        run_id=spec["run_id"],
        workflow=spec.get("workflow") or spec["node_id"],
        node=spec["node_id"],
        rev=0,
        agent=actor,
        attempt=attempt,
        session_key=f"lca-{control.turn.name}",
        model_profile=profile,
        system_sections=[
            SystemSection(
                id="lca_role",
                content=prompt,
                source_hash=hashlib.sha256(prompt.encode()).hexdigest(),
            )
        ],
        turn_context={
            "engine": "lca",
            **({"tool_routes": routes} if routes else {}),
            "settle": policy,
            "workspace_root": str(control.project.path),
        },
        knowledge_bindings=[],
        resource_bindings={
            "project_root": str(root),
            "credentials_dir": str(root / ".local/credentials"),
        },
        mcp_bindings=bindings,
        permission_policy=PermissionPolicy(
            allowed_tools=policies,
            allowed_read_globs=[],
            read_grants=[],
            allowed_write_globs=[],
            denied_read_globs=[str(root / ".local"), str(agent_dir)],
            deny_shell=True,
        ),
        session_storage={
            "agent_dir": str(agent_dir),
            "session_file": str(session_file),
        },
    )


@dataclass(frozen=True)
class BudgetStop:
    """Only a structured Pi guard result can signal an exhausted role segment."""

    reason: str
    receipts: tuple[str, ...] = ()


def _verified_receipt(control: Control, tool: str, result: object) -> str | None:
    """Share only a verified handle from a successful, authorized call in this run."""
    if not isinstance(result, dict) or result.get("ok") is not True:
        return None
    if tool.startswith("mcp__openlca__") and control.spec["agents"][control.actor].get(
        "grouped"
    ):
        tool = tool.replace("mcp__openlca__", "mcp__control_openlca__", 1)
    if tool not in {
        "mcp__control_openlca__inspect_provider",
        "mcp__control_openlca__solve_system",
        "mcp__control_openlca__create_system",
        "mcp__calculation__evaluate",
        "mcp__calculation__convert",
    }:
        return None
    if tool.removeprefix("mcp__").replace("__", ".") not in control.spec["agents"][
        control.actor
    ].get("tools", []):
        return None
    project, run = control.project, control.spec["run_id"]
    try:
        if tool in (
            "mcp__control_openlca__solve_system",
            "mcp__control_openlca__create_system",
        ):
            rid = result["system_receipt_id"]
            record = system_receipts.read_record(
                output_evidence.directory(project, run), rid
            )
            if record["operation"] != tool.split("__")[-1]:
                return None
        elif tool == "mcp__control_openlca__inspect_provider":
            rid = result["provider_receipt_id"]
            mapping_receipts.read_provider(
                mapping_receipts.directory(project, run), rid
            )
        else:
            rid = result["calculation_id"]
            calculations.read_record(calculations.directory(project, run), rid)
    except (KeyError, TypeError, ValueError, OSError):
        return None
    return rid


def _exhausted(response: dict) -> bool:
    """A diagnostic string, cancellation or network failure is not a budget signal."""
    settle = response.get("settle") or {}
    outcome = response.get("outcome") or {}
    return (
        response.get("status") == "ok"
        and settle.get("abort_reason") in ("max_turns", "same_tool_limit")
        and settle.get("submitted") is False
        and not outcome.get("model_connection_failure")
        and not outcome.get("connection_signal")
        and outcome.get("stop_reason") != "error"
    )


def run_pi(
    root: Path,
    control: Control,
    text: str,
    session_file: Path,
    attempt: int,
    emit,
    audit,
    stopped,
) -> str | BudgetStop:
    """Restore only this role's transcript. Bind a new protected tool context per turn."""
    runtime = shared_runtime(root)
    with tempfile.TemporaryDirectory(prefix="lca-pi-", dir=control.turn) as temp:
        launch = launch_spec(root, control, Path(temp), session_file, attempt)
        key = {"session_key": launch.session_key}

        # Provider IDs may repeat across assistant messages and across sessions.
        # A fresh host ID identifies each pair unambiguously in a run archive.
        pending: dict[str, tuple[str, str]] = {}
        receipts: dict[str, None] = {}

        def observe(name, event):
            if name != "turn.event" or event.get("session_key") != launch.session_key:
                return
            kind, tool = event.get("kind"), event.get("tool", "")
            provider_id = event.get("tool_call_id", "")
            if kind == "tool_call":
                call_id = uuid.uuid4().hex
                pending[provider_id] = call_id, tool
                audit(
                    "tool_call",
                    call_id=call_id,
                    provider_call_id=provider_id,
                    tool=tool,
                    args=event.get("args", {}),
                    source_time=event.get("ts"),
                )
                emit(
                    {
                        "event": "tool",
                        "agent": control.actor,
                        "tool": tool,
                        "_preview_only": True,
                    }
                )
            elif kind == "tool_result":
                pair = pending.pop(provider_id, None)
                if pair and pair[1] == tool and not event.get("is_error"):
                    if rid := _verified_receipt(control, tool, event.get("result")):
                        receipts[rid] = None
                audit(
                    "tool_result",
                    blocked=bool(
                        pair
                        and pair[1] == tool
                        and event.get("is_error")
                        and tool not in launch.permission_policy.allowed_tools
                    ),
                    call_id=pair[0] if pair else None,
                    provider_call_id=provider_id,
                    tool=tool,
                    ok=not event.get("is_error"),
                    duration_ms=event.get("duration_ms"),
                    result=event.get("result", event.get("summary")),
                    source_time=event.get("ts"),
                )
            elif kind == "settle" and event.get("settle_kind") == "budget_hint":
                audit("budget_hint", reason=event.get("detail"))

        model = launch.model_profile
        audit(
            "model_start",
            provider=model.provider,
            model=model.model_id,
            profile=model.profile_id,
            prompt_hash=launch.system_sections[0].source_hash,
        )
        try:
            runtime.add_event_handler(observe)
            runtime.request(
                "session.create", {"launch_spec": launch.to_dict()}, timeout=240
            )
            if stopped():
                audit("model_end", status="paused")
                return "已暂停。"
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    runtime.request,
                    "session.run_turn",
                    {**key, "prompt": text},
                    timeout=3850,
                )
                while not future.done():
                    try:
                        future.result(timeout=0.5)
                    except TimeoutError:
                        if stopped():
                            runtime.request("session.cancel", key, timeout=30)
                            break
                response = future.result()
            # Never archive model prose, private reasoning or the provider request.
            outcome = response.get("outcome") or {}
            settle = response.get("settle") or {}
            abort_reason = settle.get("abort_reason")
            audit(
                "model_end",
                status=response.get("status"),
                started_at=response.get("started_at"),
                ended_at=response.get("ended_at"),
                pending_calls=[call_id for call_id, _ in pending.values()],
                abort_reason=abort_reason,
                **{
                    name: outcome[name]
                    for name in (
                        "input_tokens",
                        "output_tokens",
                        "tool_calls",
                        "tool_calls_ok",
                        "sdk_retries",
                        "stop_reason",
                        "error_kind",
                    )
                    if name in outcome
                },
            )
            if _exhausted(response) and not stopped():
                return BudgetStop(str(abort_reason), tuple(receipts)[-32:])
            return str(
                abort_reason
                or response.get("message")
                or (response.get("outcome") or {}).get("error_message")
                or "未收到回合回执。"
            )
        except Exception as exc:
            audit(
                "model_end",
                status="error",
                error_kind=type(exc).__name__,
                pending_calls=[call_id for call_id, _ in pending.values()],
            )
            raise
        finally:
            runtime.remove_event_handler(observe)
            try:
                runtime.request("session.release", key, timeout=30)
            except Exception:
                # Never mask a completed delivery if the transport disconnected.
                pass
