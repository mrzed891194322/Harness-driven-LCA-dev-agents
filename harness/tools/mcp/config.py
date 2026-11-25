"""Parse harness/tools/mcp/*/v5.yaml tool contracts (§3.11 P1c)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class McpRequire:
    env: str
    config: str
    needed_by: tuple[str, ...]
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


def load_v5_contract(path: Path) -> McpV5Contract:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    reqs: list[McpRequire] = []
    for item in raw.get("requires") or []:
        if not isinstance(item, dict):
            continue
        reqs.append(
            McpRequire(
                env=str(item.get("env") or "").strip(),
                kind=str(item.get("kind") or "env"),
                config=str(item.get("config") or "").strip(),
                needed_by=tuple(str(t) for t in (item.get("needed_by") or [])),
            )
        )
    cv = raw.get("contract_version")
    server = str(raw.get("id") or path.parent.name)
    binding = str(raw.get("binding") or "")
    lifecycle = tuple(raw.get("lifecycle_tools") or ())
    host_env = tuple(raw.get("host_env") or ())
    if binding == "host" and (server != "harness_work" or path.parent.name != server):
        raise ValueError(f"{path}: binding: host is reserved for harness_work")
    for field in ("readonly_tools", "write_tools", "deny_tools"):
        if (set(lifecycle) | {"submit"}).intersection(raw.get(field) or ()):
            raise ValueError(f"{path}: lifecycle tool in {field}")
    if set(host_env).intersection(raw.get("env") or {}):
        raise ValueError(f"{path}: env overrides host_env")
    return McpV5Contract(
        binding=binding,
        lifecycle_tools=lifecycle,
        host_env=host_env,
        id=str(raw.get("id") or path.parent.name),
        contract_version=int(cv) if cv is not None else None,
        deny_tools=tuple(str(t) for t in (raw.get("deny_tools") or [])),
        readonly_tools=tuple(str(t) for t in (raw.get("readonly_tools") or [])),
        write_tools=tuple(str(t) for t in (raw.get("write_tools") or [])),
        requires=tuple(reqs),
    )