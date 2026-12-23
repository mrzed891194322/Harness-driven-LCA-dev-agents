"""Load tool plugins and expand them into harness MCP + skill channels.

Plugin packages follow a common layout (optional ``.claude-plugin/plugin.json``,
root ``.mcp.json``, ``skills/*/SKILL.md``) — the same shape used by Claude Code
plugins — plus harness-only ``harness.yaml`` for permissions.

Plugins live under ``harness/tools/<plugin-id>/`` (not a nested plugins/ folder).
Harness keeps permission supplements (readonly_tools / write_tools / deny_tools,
timeouts, host binding notes) in ``harness.yaml`` beside the plugin — not in
``.claude-plugin/plugin.json``.

Tool id mapping: some hosts namespace tools as
``mcp__plugin_<plugin>_<server>__<tool>``. Harness / pi keep the binding key as
the ``.mcp.json`` server name, so tools stay ``mcp__<server>__<tool>`` and
existing ``mcp_allow`` / readiness checks do not silently drift.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

_VAR_RE = re.compile(
    r"\$\{(CLAUDE_PLUGIN_ROOT|CLAUDE_PLUGIN_DATA|CLAUDE_PROJECT_DIR)\}"
)
_UNSUPPORTED_COMPONENT_DIRS = ("hooks", "commands", "agents")
# Non-plugin entries under harness/tools/ — never treat as tool plugins.
_RESERVED_TOOL_DIRS = frozenset({"shared", "_adapter", "__pycache__"})
# Host-bound system tool server (D20): never mountable through an agent file ``tools:``.
_HOST_BOUND_SERVER = "harness_control"
SYSTEM_ACTIONS = frozenset({"send", "deliver", "node_status"})


class PluginAdapterError(ValueError):
    """Invalid or unsupported tool plugin for harness."""


@dataclass(frozen=True)
class ServerPermissions:
    readonly_tools: tuple[str, ...] = ()
    write_tools: tuple[str, ...] = ()
    deny_tools: tuple[str, ...] = ()
    lifecycle_tools: tuple[str, ...] = ()
    tool_timeout_sec: int = 60
    binding: str = ""
    host_env: tuple[str, ...] = ()
    requires: tuple[dict, ...] = ()
    contract_version: int | None = None


@dataclass(frozen=True)
class ResolvedMcpServer:
    name: str
    command: str
    args: tuple[str, ...]
    env: dict[str, str]
    timeout_ms: int
    permissions: ServerPermissions
    plugin_id: str
    source: str


@dataclass(frozen=True)
class ResolvedPlugin:
    plugin_id: str
    name: str
    root: Path
    mcp_servers: tuple[ResolvedMcpServer, ...]
    skill_paths: tuple[str, ...]  # repo-root-relative paths to SKILL.md
    unsupported: tuple[str, ...] = ()
    manifest_path: str = ""


def _repo_rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _expand_text(
    text: str,
    *,
    plugin_root: Path,
    project_dir: Path,
    plugin_data: Path,
) -> str:
    mapping = {
        "CLAUDE_PLUGIN_ROOT": str(plugin_root.resolve()),
        "CLAUDE_PLUGIN_DATA": str(plugin_data.resolve()),
        "CLAUDE_PROJECT_DIR": str(project_dir.resolve()),
    }

    def repl(match: re.Match[str]) -> str:
        return mapping[match.group(1)]

    return _VAR_RE.sub(repl, text)


def _expand_value(
    value: Any,
    *,
    plugin_root: Path,
    project_dir: Path,
    plugin_data: Path,
) -> Any:
    if isinstance(value, str):
        return _expand_text(
            value,
            plugin_root=plugin_root,
            project_dir=project_dir,
            plugin_data=plugin_data,
        )
    if isinstance(value, list):
        return [
            _expand_value(
                item,
                plugin_root=plugin_root,
                project_dir=project_dir,
                plugin_data=plugin_data,
            )
            for item in value
        ]
    if isinstance(value, dict):
        return {
            str(k): _expand_value(
                v,
                plugin_root=plugin_root,
                project_dir=project_dir,
                plugin_data=plugin_data,
            )
            for k, v in value.items()
        }
    return value


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PluginAdapterError(f"{path}: invalid JSON: {exc}") from exc


def _as_mcp_map(raw: Any, *, source: Path) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if isinstance(raw, str):
        path = (source.parent / raw).resolve() if not Path(raw).is_absolute() else Path(raw)
        # Manifest paths are relative to plugin root; caller passes plugin root file context.
        raise PluginAdapterError(
            f"{source}: mcpServers path references are resolved by load_plugin; got stray {raw!r}"
        )
    if isinstance(raw, list):
        out: dict[str, dict[str, Any]] = {}
        for item in raw:
            out.update(_as_mcp_map(item, source=source))
        return out
    if not isinstance(raw, dict):
        raise PluginAdapterError(f"{source}: mcpServers must be object/array/path, got {type(raw).__name__}")
    if "mcpServers" in raw and isinstance(raw["mcpServers"], dict):
        raw = raw["mcpServers"]
    # Bare map of server-name -> config (no nested mcpServers).
    out = {}
    for name, cfg in raw.items():
        if not isinstance(cfg, dict):
            raise PluginAdapterError(f"{source}: server {name!r} config must be an object")
        out[str(name)] = dict(cfg)
    return out


def _load_mcp_servers_file(path: Path, *, plugin_root: Path) -> dict[str, dict[str, Any]]:
    raw = _load_json(path)
    if isinstance(raw, dict) and "mcpServers" in raw:
        return _as_mcp_map(raw["mcpServers"], source=path)
    if isinstance(raw, dict):
        # Allow omitting the mcpServers wrapper.
        return _as_mcp_map(raw, source=path)
    raise PluginAdapterError(f"{path}: expected object with mcpServers")


def _resolve_mcp_path_ref(ref: str, *, plugin_root: Path, source: Path) -> Path:
    text = ref.strip()
    if text.startswith("./") or text == ".":
        path = (plugin_root / text).resolve()
    else:
        path = (plugin_root / text).resolve()
    try:
        path.relative_to(plugin_root.resolve())
    except ValueError as exc:
        raise PluginAdapterError(f"{source}: mcpServers path escapes plugin root: {ref}") from exc
    if not path.is_file():
        raise PluginAdapterError(f"{source}: mcpServers path not found: {ref}")
    return path


def _collect_mcp_servers(
    *,
    plugin_root: Path,
    manifest: dict[str, Any],
    manifest_path: Path | None,
) -> dict[str, dict[str, Any]]:
    servers: dict[str, dict[str, Any]] = {}
    default_mcp = plugin_root / ".mcp.json"
    if default_mcp.is_file():
        servers.update(_load_mcp_servers_file(default_mcp, plugin_root=plugin_root))
    declared = manifest.get("mcpServers")
    if declared is None:
        return servers
    source = manifest_path or (plugin_root / ".claude-plugin/plugin.json")

    def merge_one(item: Any) -> None:
        nonlocal servers
        if isinstance(item, str):
            path = _resolve_mcp_path_ref(item, plugin_root=plugin_root, source=source)
            servers.update(_load_mcp_servers_file(path, plugin_root=plugin_root))
            return
        if isinstance(item, dict):
            # Inline map or wrapped.
            if "mcpServers" in item and isinstance(item["mcpServers"], dict):
                servers.update(_as_mcp_map(item["mcpServers"], source=source))
            else:
                servers.update(_as_mcp_map(item, source=source))
            return
        raise PluginAdapterError(f"{source}: unsupported mcpServers entry type {type(item).__name__}")

    if isinstance(declared, list):
        for item in declared:
            merge_one(item)
    else:
        merge_one(declared)
    return servers


def _discover_skill_dirs(plugin_root: Path, manifest: dict[str, Any]) -> list[Path]:
    dirs: list[Path] = []
    default = plugin_root / "skills"
    if default.is_dir():
        dirs.append(default)
    extra = manifest.get("skills")
    if extra is None:
        return dirs
    items = extra if isinstance(extra, list) else [extra]
    for item in items:
        if item in (".", "./"):
            dirs.append(plugin_root)
            continue
        text = str(item).strip()
        if not text.startswith("./") and text != ".":
            # Claude requires ./ for component paths; still accept bare relative for harness.
            rel = text[2:] if text.startswith("./") else text
        else:
            rel = "." if text in (".", "./") else text[2:]
        path = (plugin_root / rel).resolve()
        try:
            path.relative_to(plugin_root.resolve())
        except ValueError as exc:
            raise PluginAdapterError(f"skills path escapes plugin root: {item}") from exc
        if path.is_dir():
            dirs.append(path)
        else:
            raise PluginAdapterError(f"skills path not found: {item}")
    return dirs


def _skill_md_paths(skill_dirs: list[Path], *, repo_root: Path) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for base in skill_dirs:
        # Either base/SKILL.md or base/<name>/SKILL.md
        direct = base / "SKILL.md"
        candidates: list[Path] = []
        if direct.is_file():
            candidates.append(direct)
        if base.is_dir():
            for child in sorted(base.iterdir()):
                skill = child / "SKILL.md"
                if child.is_dir() and skill.is_file():
                    candidates.append(skill)
        for skill in candidates:
            rel = _repo_rel(repo_root, skill)
            if rel not in seen:
                seen.add(rel)
                found.append(rel)
    return found


def _load_harness_sidecar(plugin_root: Path) -> dict[str, Any]:
    for name in ("harness.yaml", "harness.yml"):
        path = plugin_root / name
        if path.is_file():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if not isinstance(raw, dict):
                raise PluginAdapterError(f"{path}: must be a mapping")
            return raw
    return {}


def _permissions_for(server: str, sidecar: dict[str, Any]) -> ServerPermissions:
    servers = sidecar.get("servers") or {}
    cfg = servers.get(server) if isinstance(servers, dict) else None
    if cfg is None and isinstance(sidecar.get("readonly_tools"), list):
        # Flat sidecar applying to every server in the plugin.
        cfg = sidecar
    cfg = cfg if isinstance(cfg, dict) else {}
    cv = cfg.get("contract_version", sidecar.get("contract_version"))
    return ServerPermissions(
        readonly_tools=tuple(str(t) for t in (cfg.get("readonly_tools") or [])),
        write_tools=tuple(str(t) for t in (cfg.get("write_tools") or [])),
        deny_tools=tuple(str(t) for t in (cfg.get("deny_tools") or [])),
        lifecycle_tools=tuple(str(t) for t in (cfg.get("lifecycle_tools") or [])),
        tool_timeout_sec=int(cfg.get("tool_timeout_sec") or sidecar.get("tool_timeout_sec") or 60),
        binding=str(cfg.get("binding") or ""),
        host_env=tuple(str(t) for t in (cfg.get("host_env") or [])),
        requires=tuple(item for item in (cfg.get("requires") or []) if isinstance(item, dict)),
        contract_version=int(cv) if cv is not None else None,
    )


def _stdio_binding(
    name: str,
    cfg: dict[str, Any],
    *,
    plugin_id: str,
    plugin_root: Path,
    project_dir: Path,
    plugin_data: Path,
    source: str,
    permissions: ServerPermissions,
) -> ResolvedMcpServer:
    if cfg.get("url") or str(cfg.get("type") or "").lower() in {"http", "sse", "streamable-http"}:
        raise PluginAdapterError(
            f"{source}: server {name!r} is HTTP/SSE MCP; harness McpBinding is stdio-only"
        )
    command = cfg.get("command")
    if not command or not isinstance(command, str):
        raise PluginAdapterError(f"{source}: server {name!r} needs stdio command")
    expanded = _expand_value(
        {
            "command": command,
            "args": list(cfg.get("args") or []),
            "env": {str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
        },
        plugin_root=plugin_root,
        project_dir=project_dir,
        plugin_data=plugin_data,
    )
    command_x = str(expanded["command"])
    args_x = [str(a) for a in expanded["args"]]
    env_x = {str(k): str(v) for k, v in expanded["env"].items()}
    # Remaining $ would be rejected by check_mcp_env; fail here with a clearer hint.
    for label, text in [("command", command_x), *[("args", a) for a in args_x], *[("env", v) for v in env_x.values()]]:
        if "$" in text:
            raise PluginAdapterError(
                f"{source}: server {name!r} {label} still contains '$' after expanding "
                f"CLAUDE_PLUGIN_ROOT/DATA/PROJECT_DIR: {text[:120]}"
            )
    timeout_ms = int(cfg.get("timeout_ms") or permissions.tool_timeout_sec * 1000)
    return ResolvedMcpServer(
        name=name,
        command=command_x,
        args=tuple(args_x),
        env=env_x,
        timeout_ms=timeout_ms,
        permissions=permissions,
        plugin_id=plugin_id,
        source=source,
    )


def tools_root(repo_root: Path) -> Path:
    return (repo_root / "harness" / "tools").resolve()


# Eval-only skill/tool packages (gitignored). Official plugins under harness/tools win on id clash.
BENCHMARK_LCI_TOOLS = Path(".benchmark/lci/harness/tools-v6")


def tool_scan_dirs(repo_root: Path) -> tuple[Path, ...]:
    return (
        tools_root(repo_root),
        (repo_root / BENCHMARK_LCI_TOOLS).resolve(),
    )


def plugin_dir(repo_root: Path, plugin_id: str) -> Path:
    """Resolve plugin id; prefer harness/tools, then .benchmark eval tools-v6."""
    raw_id = (plugin_id or "").strip()
    for base in tool_scan_dirs(repo_root):
        cand = (base / raw_id).resolve()
        if cand.is_dir() and is_plugin_dir(cand):
            return cand
    return (tools_root(repo_root) / raw_id).resolve()


def is_plugin_dir(path: Path) -> bool:
    """True when a harness/tools child looks like a tool plugin."""
    if not path.is_dir() or path.name in _RESERVED_TOOL_DIRS or path.name.startswith("."):
        return False
    return ((path / ".mcp.json").is_file() or (path / ".claude-plugin" / "plugin.json").is_file()
            or any((path / "skills").glob("*/SKILL.md")))


def list_plugins(repo_root: Path) -> list[str]:
    found: dict[str, Path] = {}
    for base in tool_scan_dirs(repo_root):
        if not base.is_dir():
            continue
        for p in base.iterdir():
            if is_plugin_dir(p) and p.name not in found:
                found[p.name] = p  # first scan dir wins (harness/tools first)
    return sorted(found)


def load_plugin(repo_root: Path, plugin_id: str, *, allow_host_binding: bool = False) -> ResolvedPlugin:
    """Load one tool plugin from harness/tools/<id>/ or .benchmark eval tools-v6/<id>/."""
    raw_id = (plugin_id or "").strip()
    if not raw_id or "/" in raw_id or raw_id.startswith(".") or ".." in raw_id:
        raise PluginAdapterError(f"invalid plugin id: {plugin_id!r}")
    if raw_id in _RESERVED_TOOL_DIRS:
        raise PluginAdapterError(f"not a plugin directory: {raw_id!r}")
    root = plugin_dir(repo_root, raw_id)
    if not root.is_dir() or not is_plugin_dir(root):
        raise PluginAdapterError(
            f"plugin not found: {raw_id!r} (searched {[str(b.relative_to(repo_root.resolve()) if b.is_relative_to(repo_root.resolve()) else b) for b in tool_scan_dirs(repo_root)]}; "
            f"need .mcp.json, .claude-plugin/plugin.json or skills/*/SKILL.md)"
        )

    manifest_path = root / ".claude-plugin" / "plugin.json"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        data = _load_json(manifest_path)
        if not isinstance(data, dict):
            raise PluginAdapterError(f"{manifest_path}: must be a JSON object")
        manifest = data
        name = str(manifest.get("name") or "").strip()
        if not name:
            raise PluginAdapterError(f"{manifest_path}: name is required when plugin.json exists")
        if name != name.lower() or " " in name or "_" in name:
            # kebab-case: warn softly by requiring lowercase and hyphens/digits only.
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
                raise PluginAdapterError(f"{manifest_path}: name must be kebab-case, got {name!r}")
    else:
        name = raw_id

    unsupported = [d for d in _UNSUPPORTED_COMPONENT_DIRS if (root / d).exists()]
    if any(k in manifest for k in ("hooks", "commands", "agents")):
        for key in ("hooks", "commands", "agents"):
            if key in manifest and key not in unsupported:
                unsupported.append(key)

    plugin_data = (repo_root / ".local" / "plugin-data" / raw_id).resolve()
    plugin_data.mkdir(parents=True, exist_ok=True)

    mcp_raw = _collect_mcp_servers(
        plugin_root=root,
        manifest=manifest,
        manifest_path=manifest_path if manifest_path.is_file() else None,
    )
    sidecar = _load_harness_sidecar(root)
    servers: list[ResolvedMcpServer] = []
    source_label = _repo_rel(repo_root, root)
    for server_name, cfg in mcp_raw.items():
        perms = _permissions_for(server_name, sidecar)
        if perms.binding == "host":
            if not allow_host_binding or server_name != _HOST_BOUND_SERVER:
                raise PluginAdapterError(
                    f"{source_label}: binding: host is reserved for host-bound "
                    f"{_HOST_BOUND_SERVER}; server {server_name!r} cannot be agent-mounted"
                )
        servers.append(
            _stdio_binding(
                server_name,
                cfg,
                plugin_id=raw_id,
                plugin_root=root,
                project_dir=repo_root,
                plugin_data=plugin_data,
                source=source_label,
                permissions=perms,
            )
        )

    skill_dirs = _discover_skill_dirs(root, manifest)
    skills = _skill_md_paths(skill_dirs, repo_root=repo_root)

    return ResolvedPlugin(
        plugin_id=raw_id,
        name=name,
        root=root,
        mcp_servers=tuple(servers),
        skill_paths=tuple(skills),
        unsupported=tuple(unsupported),
        manifest_path=_repo_rel(repo_root, manifest_path) if manifest_path.is_file() else "",
    )


def resolve_plugins(repo_root: Path, plugin_ids: list[str]) -> list[ResolvedPlugin]:
    """Load agent-mountable plugins; reject host-bound ids and duplicate server names."""
    out: list[ResolvedPlugin] = []
    seen_servers: dict[str, str] = {}
    for plugin_id in plugin_ids:
        if (plugin_id or "").strip() == _HOST_BOUND_SERVER:
            raise PluginAdapterError(
                f"{_HOST_BOUND_SERVER!r} is host-bound and cannot appear in an agent's tools"
            )
        plugin = load_plugin(repo_root, plugin_id, allow_host_binding=False)
        for server in plugin.mcp_servers:
            if server.name in seen_servers:
                raise PluginAdapterError(
                    f"duplicate MCP server binding {server.name!r} from plugins "
                    f"{seen_servers[server.name]!r} and {plugin.plugin_id!r}"
                )
            seen_servers[server.name] = plugin.plugin_id
        out.append(plugin)
    return out


def permissions_as_v5_dict(server: ResolvedMcpServer) -> dict[str, Any]:
    """Shape compatible with the fields mcp_permission_tools reads from plugin harness.yaml."""
    p = server.permissions
    return {
        "id": server.name,
        "readonly_tools": list(p.readonly_tools),
        "write_tools": list(p.write_tools),
        "deny_tools": list(p.deny_tools),
        "lifecycle_tools": list(p.lifecycle_tools),
        "tool_timeout_sec": p.tool_timeout_sec,
        "binding": p.binding,
        "host_env": list(p.host_env),
        "requires": [dict(item) for item in p.requires],
        "contract_version": p.contract_version,
        "command": server.command,
        "args": list(server.args),
        "env": dict(server.env),
    }
