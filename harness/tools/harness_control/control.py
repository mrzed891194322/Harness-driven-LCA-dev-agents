"""Per-turn protected context for the system tools (written by the host, read-only to the agent).

``WORKFLOW_CONTROL_CONTEXT`` names ``control_context.json`` in the host-owned turn directory
(``workspace/tmp/pi-workflow/<run>/<session>/``), outside every agent write root.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

PROTOCOL = 4


def tool_descriptors(message_schema: dict[str, Any], visible: list[str]) -> list[dict[str, Any]]:
    """MCP descriptors for the system actions this agent may see (D20: role-filtered)."""
    from backend.workflow.node_exits import DELIVER_SCHEMA, NODE_STATUS_SCHEMA

    send_schema = json.loads(json.dumps(message_schema))
    # for_spec is prefilled by the host when omitted
    send_schema["required"] = [k for k in send_schema.get("required", []) if k != "for_spec"]
    send_schema.pop("$schema", None)
    send_schema.pop("title", None)
    table = {
        "send": ("发送一条节点内消息并结束本回合（子 agent 只能发给编排者；编排者发给一个子 agent）。", send_schema),
        "deliver": ("编排者结束本节点：exit=submit / blocked / redo_upstream / failed；被接受即结束本回合。", DELIVER_SCHEMA),
        "node_status": ("只读：本节点派工记录、各 agent 返工次数、reviewer 最近意见、剩余预算。不结束回合。",
                        NODE_STATUS_SCHEMA),
    }
    return [{"name": n, "description": d, "inputSchema": s} for n, (d, s) in table.items() if n in visible]


def tools_hash(descriptors: list[dict[str, Any]]) -> str:
    """binding_hash: drift detection for the send / deliver schemas (§8)."""
    blob = json.dumps(descriptors, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_context(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    raw = path or os.environ["WORKFLOW_CONTROL_CONTEXT"]
    data = json.loads(Path(raw).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("protocol") != PROTOCOL:
        raise ValueError("control context protocol mismatch")
    return data


def accepted_record(context_path: Path, round_no: int) -> Path:
    """First accepted envelope of this round, beside the context file (host witness)."""
    return context_path.with_name(f"accepted-{int(round_no)}.json")


def repo_root_from_env() -> Path:
    value = os.environ.get("WORKFLOW_REPO_ROOT")
    if not value or not Path(value).is_absolute() or not (Path(value) / "harness/specs").is_dir():
        raise ValueError("WORKFLOW_REPO_ROOT must identify the host repository")
    return Path(value).resolve()
