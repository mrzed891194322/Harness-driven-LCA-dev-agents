"""Build an exact Pi tool allowlist from a frozen LCA assignment."""

from __future__ import annotations

import hashlib
import os
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, TimeoutError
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

from .control import Control
from .storage import atomic_json


def business_bindings(root: Path, tools: list[str]) -> dict[str, McpBinding]:
    """Only registered read operations, never wildcard, CLI or implicit extra MCP grants."""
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
    raw_files = [s["path"] for s in spec["sources"]]
    policies = [
        *(["read"] if raw_files else []),
        *(f"mcp__harness_control__{action}" for action in actions),
        *("mcp__" + tool.replace(".", "__") for tool in cfg.get("tools", [])),
    ]
    bindings = business_bindings(root, cfg.get("tools", []))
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
    handoffs = "、".join(k for k in ("send", "deliver", "pause") if k in actions)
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
        "nudge_text": f"本轮尚无接收回执。请检查当前进展，决定如何继续。结束动作仅限 {handoffs}。",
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
            allowed_read_globs=raw_files,
            read_grants=raw_files,
            allowed_write_globs=[],
            deny_shell=True,
        ),
        session_storage={
            "agent_dir": str(agent_dir),
            "session_file": str(session_file),
        },
    )


def run_pi(
    root: Path,
    control: Control,
    text: str,
    session_file: Path,
    attempt: int,
    emit,
    stopped,
) -> str:
    """Restore only this role's transcript. Bind a new protected tool context per turn."""
    runtime = shared_runtime(root)
    with tempfile.TemporaryDirectory(prefix="lca-pi-") as temp:
        launch = launch_spec(root, control, Path(temp), session_file, attempt)
        key = {"session_key": launch.session_key}

        def observe(name, event):
            if (
                name == "turn.event"
                and event.get("session_key") == launch.session_key
                and event.get("kind") == "tool_call"
            ):
                emit(
                    {
                        "event": "tool",
                        "agent": control.actor,
                        "tool": event.get("tool", ""),
                    }
                )

        try:
            runtime.add_event_handler(observe)
            runtime.request(
                "session.create", {"launch_spec": launch.to_dict()}, timeout=240
            )
            if stopped():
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
            return str(
                (response.get("settle") or {}).get("abort_reason")
                or response.get("message")
                or (response.get("outcome") or {}).get("error_message")
                or "未收到回合回执。"
            )
        finally:
            runtime.remove_event_handler(observe)
            try:
                runtime.request("session.release", key, timeout=30)
            except Exception:
                # Never mask a completed delivery if the transport disconnected.
                pass
