"""Per-agent model / thinking chosen on /plan 工作流编排 (GUI setting, not harness YAML).

Stored in `.local/workflow-agent-models.json` as {"<workflow>/<node>.<agent>": {"model": ref, "thinking": level}}
(harness-arch-v6 D22, O6: keys carry the workflow; old ``<node>.<agent>`` keys are not migrated and are ignored).
Applied to the loaded nodes at run start; an empty entry falls back to the agent file, then the global default.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

THINKING_LEVELS = ("", "off", "minimal", "low", "medium", "high", "xhigh")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def settings_file(root: Path) -> Path:
    return root / ".local" / "workflow-agent-models.json"


def key(workflow: str, node: str, agent: str) -> str:
    return f"{workflow}/{node}.{agent}"


def load(root: Path) -> dict[str, dict[str, str]]:
    path = settings_file(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, dict[str, str]] = {}
    if isinstance(data, dict):
        for k, value in data.items():
            if isinstance(value, dict) and "/" in str(k):
                entry = {f: str(value.get(f) or "") for f in ("model", "thinking") if value.get(f)}
                if entry:
                    out[str(k)] = entry
    return out


def save(root: Path, workflow: str, node: str, agent: str, model: str = "", thinking: str = "") -> dict[str, dict[str, str]]:
    if not all(_ID.match(x or "") for x in (workflow, node, agent)):
        raise ValueError("无效的工作流、节点或 agent")
    if thinking not in THINKING_LEVELS:
        raise ValueError(f"无效的思考档位：{thinking}")
    data = load(root)
    k = key(workflow, node, agent)
    entry = {f: v for f, v in (("model", model.strip()), ("thinking", thinking)) if v}
    if entry:
        data[k] = entry
    else:
        data.pop(k, None)
    path = settings_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return data


def apply(nodes: list[Any], overrides: dict[str, dict[str, str]]) -> list[Any]:
    """Copies of the nodes with GUI model/thinking applied to their agent files."""
    out = []
    for node in nodes:
        cfgs = {}
        changed = False
        for agent in node.all_agents:
            cfg = node.agent(agent)
            update = {k: v for k, v in (overrides.get(key(node.workflow, node.id, agent)) or {}).items() if v}
            if update:
                cfg = cfg.model_copy(update=update)
                changed = True
            cfgs[agent] = cfg
        if changed:
            node = node.model_copy()
            node._cfgs = cfgs
        out.append(node)
    return out
