"""Host-controlled blocks (harness-arch-v6 §5.3, §6.1): what the next turn of an agent must see.

Two kinds only: ``message`` (the message just routed to that agent) and ``check_failure`` (product-check
findings returned to the orchestrator after ``deliver exit=submit``). A block opens when the host routes,
and is consumed by the receiver's next turn. Stored in the LangGraph state as plain dicts.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal, get_args

BlockKind = Literal["message", "check_failure"]
BLOCK_KINDS = get_args(BlockKind)
KIND_MESSAGE = "message"
KIND_CHECK_FAILURE = "check_failure"


@dataclass
class HostBlock:
    id: str
    kind: str
    target_agent: str
    node_run_key: str
    round: int = 1
    payload_ref: str = ""  # workspace-relative file (message record / feedback round)
    snapshot_sha256: str = ""
    status: Literal["open", "consumed"] = "open"


@dataclass
class HostBlockStore:
    blocks: list[HostBlock] = field(default_factory=list)

    @classmethod
    def from_state(cls, raw: list[dict] | None) -> HostBlockStore:
        keys = HostBlock.__dataclass_fields__
        return cls([HostBlock(**{k: v for k, v in item.items() if k in keys}) for item in raw or []
                    if isinstance(item, dict)])

    def open(self, kind: str, *, target_agent: str, node_run_key: str, round: int, payload_ref: str,
             snapshot_sha256: str = "") -> HostBlock:
        if kind not in BLOCK_KINDS:
            raise ValueError(f"unknown host block kind {kind!r}")
        block = HostBlock(f"hb-{len(self.blocks) + 1}", kind, target_agent, node_run_key, round, payload_ref,
                          snapshot_sha256)
        self.blocks.append(block)
        return block

    def take(self, agent: str) -> list[HostBlock]:
        """Open blocks for ``agent`` (marked consumed)."""
        out = [b for b in self.blocks if b.target_agent == agent and b.status == "open"]
        for block in out:
            block.status = "consumed"
        return out

    def to_state(self) -> list[dict]:
        return [asdict(b) for b in self.blocks]
