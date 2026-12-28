"""One local stdio MCP per tool package, with an explicit operation policy."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Policy(Strict):
    readonly_tools: list[str]
    write_tools: list[str] = []
    deny_tools: list[str] = []
    tool_timeout_sec: int = Field(default=60, gt=0)
    contract_version: int = 1


class Stdio(Strict):
    command: str = Field(min_length=1)
    args: list[str] = []
    env: dict[str, str] = {}
    timeout_ms: int = Field(default=0, ge=0)


class Server(Stdio):
    name: str
    permissions: Policy


class Plugin(Strict):
    mcp_servers: list[Server]


def load_plugin(repo_root: Path, plugin_id: str) -> Plugin:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", plugin_id) or plugin_id == "harness_control":
        raise ValueError(f"无效业务工具名 {plugin_id}")
    path = repo_root / "harness/tools" / plugin_id
    for file in (path / ".mcp.json", path / "harness.yaml"):
        if file.resolve() != file.absolute() or not file.is_file():
            raise ValueError(f"缺少本地工具声明 {file}")
    raw = json.loads((path / ".mcp.json").read_bytes())
    try:
        sidecar = yaml.safe_load((path / "harness.yaml").read_text("utf8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{plugin_id} 权限配置无效") from exc
    for config, key in [(raw, "mcpServers"), (sidecar, "servers")]:
        if (
            not isinstance(config, dict)
            or not isinstance(config.get(key), dict)
            or set(config[key]) != {plugin_id}
        ):
            raise ValueError(f"{path} 必须声明同名服务 {plugin_id}")
    policy = Policy.model_validate(sidecar["servers"][plugin_id])
    stdio = Stdio.model_validate(raw["mcpServers"][plugin_id])

    def expand(value: str):
        value = value.replace("${CLAUDE_PLUGIN_ROOT}", str(path.resolve()))
        if "$" in value:
            raise ValueError(f"{plugin_id} 存在未解析的变量")
        return value

    return Plugin(
        mcp_servers=[
            Server(
                name=plugin_id,
                permissions=policy,
                command=expand(stdio.command),
                args=[expand(x) for x in stdio.args],
                env={k: expand(v) for k, v in stdio.env.items()},
                timeout_ms=stdio.timeout_ms or 1000 * policy.tool_timeout_sec,
            )
        ]
    )
