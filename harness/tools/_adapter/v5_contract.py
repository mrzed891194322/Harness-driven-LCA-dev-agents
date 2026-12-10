"""MCP permission contracts from plugin harness.yaml (and flat YAML for tests)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class McpRequire:
    env: str
    kind: str = "env"


@dataclass(frozen=True)
class McpV5Contract:
    id: str
    contract_version: int | None
    deny_tools: tuple[str, ...]
    readonly_tools: tuple[str, ...]
    write_tools: tuple[str, ...]
    requires: tuple[McpRequire, ...]
    binding: str
    lifecycle_tools: tuple[str, ...]
    host_env: tuple[str, ...]


def _normalize_server_raw(raw: dict, *, default_id: str) -> dict:
    return {
        "id": str(raw.get("id") or default_id),
        "contract_version": raw.get("contract_version"),
        "deny_tools": list(raw.get("deny_tools") or []),
        "readonly_tools": list(raw.get("readonly_tools") or []),
        "write_tools": list(raw.get("write_tools") or []),
        "requires": list(raw.get("requires") or []),
        "binding": str(raw.get("binding") or ""),
        "lifecycle_tools": list(raw.get("lifecycle_tools") or []),
        "host_env": list(raw.get("host_env") or []),
        "env": dict(raw.get("env") or {}),
    }


def _contract_from_raw(raw: dict, *, path: Path) -> McpV5Contract:
    reqs: list[McpRequire] = []
    for item in raw.get("requires") or []:
        if not isinstance(item, dict):
            continue
        reqs.append(
            McpRequire(
                env=str(item.get("env") or "").strip(),
                kind=str(item.get("kind") or "env"),
            )
        )
    cv = raw.get("contract_version")
    server = str(raw.get("id") or path.parent.name)
    binding = str(raw.get("binding") or "")
    lifecycle = tuple(str(t) for t in (raw.get("lifecycle_tools") or ()))
    host_env = tuple(str(t) for t in (raw.get("host_env") or ()))
    if binding == "host" and server != "harness_control":
        raise ValueError(f"{path}: binding: host is reserved for harness_control")
    for field in ("readonly_tools", "write_tools", "deny_tools"):
        if (set(lifecycle) | {"send", "deliver"}).intersection(raw.get(field) or ()):
            raise ValueError(f"{path}: lifecycle tool in {field}")
    if binding != "host":
        declared = set(lifecycle).union(*(raw.get(f) or () for f in ("readonly_tools", "write_tools", "deny_tools")))
        if declared & {"send", "deliver", "node_status"}:
            raise ValueError(f"{path}: user tool packages cannot declare system actions send/deliver/node_status (D20)")
    if set(host_env).intersection(raw.get("env") or {}):
        raise ValueError(f"{path}: env overrides host_env")
    return McpV5Contract(
        binding=binding,
        lifecycle_tools=lifecycle,
        host_env=host_env,
        id=server,
        contract_version=int(cv) if cv is not None else None,
        deny_tools=tuple(str(t) for t in (raw.get("deny_tools") or [])),
        readonly_tools=tuple(str(t) for t in (raw.get("readonly_tools") or [])),
        write_tools=tuple(str(t) for t in (raw.get("write_tools") or [])),
        requires=tuple(reqs),
    )


def load_v5_contract(path: Path) -> McpV5Contract:
    """Load a flat contract YAML or a plugin ``harness.yaml`` (servers.<id>)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: must be a mapping")
    if isinstance(raw.get("servers"), dict):
        # harness.yaml shape
        if path.parent.name in raw["servers"]:
            server_raw = raw["servers"][path.parent.name]
        elif len(raw["servers"]) == 1:
            server_raw = next(iter(raw["servers"].values()))
        else:
            raise ValueError(f"{path}: harness.yaml has multiple servers; use load_plugin_contract")
        raw = _normalize_server_raw(server_raw if isinstance(server_raw, dict) else {}, default_id=path.parent.name)
    return _contract_from_raw(raw, path=path)


def load_plugin_contract(plugin_root: Path, server_id: str | None = None) -> McpV5Contract:
    """Load contract for a tool plugin directory via ``harness.yaml``."""
    path = plugin_root / "harness.yaml"
    if not path.is_file():
        raise FileNotFoundError(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: must be a mapping")
    sid = server_id or plugin_root.name
    if isinstance(raw.get("servers"), dict):
        if sid not in raw["servers"]:
            raise ValueError(f"{path}: missing servers.{sid}")
        server_raw = raw["servers"][sid]
        if not isinstance(server_raw, dict):
            raise ValueError(f"{path}: servers.{sid} must be a mapping")
        raw = _normalize_server_raw(server_raw, default_id=sid)
    else:
        raw = _normalize_server_raw(raw, default_id=sid)
    return _contract_from_raw(raw, path=path)
