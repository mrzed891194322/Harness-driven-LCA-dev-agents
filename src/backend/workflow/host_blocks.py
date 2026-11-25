"""宿主受控块（§3.9 P1d）：在节点内追踪 rework / check_failure 等块状态。

P1d–P10：注入仍走 ``feedback`` → ``<rework>`` / ``<re_review>`` 兼容路径；块仅作状态与审计。
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, get_args

BlockStatus = Literal["open", "consumed", "closed"]
BlockKind = Literal["review_result", "rework", "check_failure", "task", "handoff", "result", "re_review"]

BLOCK_KINDS = get_args(BlockKind)

KIND_RESULT = "result"
KIND_REWORK = "rework"
KIND_CHECK_FAILURE = "check_failure"
KIND_REVIEW_RESULT = "review_result"


@dataclass
class HostBlock:
    id: str
    kind: str
    tag: str = ""
    source_agent: str = ""
    source_spec_id: str = ""
    source_submit_sha256: str = ""
    target_agent: str = ""
    node_run_key: str = ""
    round: int = 1
    payload_ref: str = ""
    snapshot_sha256: str = ""
    status: BlockStatus = "open"
    closed_by: str = ""
    closed_reason: str = ""

    def close(self, *, by: str, reason: str) -> None:
        self.status = "closed"
        self.closed_by = by
        self.closed_reason = reason


@dataclass
class ReviewState:
    status: str = "pending"  # pending | approved | rejected | stale
    mode: str = "review"  # review | redo
    target_digest: str | None = None
    approved_digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> ReviewState:
        if not data:
            return cls()
        return cls(
            status=str(data.get("status") or "pending"),
            mode=str(data.get("mode") or "review"),
            target_digest=data.get("target_digest"),
            approved_digest=data.get("approved_digest"),
        )


@dataclass
class HostBlockStore:
    blocks: list[HostBlock] = field(default_factory=list)
    review: ReviewState = field(default_factory=ReviewState)

    @classmethod
    def from_state(cls, raw_blocks: list[dict] | None, review: dict | None) -> HostBlockStore:
        blocks = []
        for item in raw_blocks or []:
            if isinstance(item, dict):
                blocks.append(HostBlock(**{k: v for k, v in item.items() if k in HostBlock.__dataclass_fields__}))
        return cls(blocks=blocks, review=ReviewState.from_dict(review))

    def _new_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def open_block(
        self,
        kind: str,
        *,
        target_agent: str,
        node_run_key: str,
        source_agent: str,
        payload_ref: str = "",
        round: int = 1,
        tag: str = "",
        snapshot_sha256: str = "",
    ) -> HostBlock:
        if kind in (KIND_REWORK, KIND_CHECK_FAILURE):
            for old in self.open_blocks_for_agent(target_agent, node_run_key):
                if old.kind == kind:
                    old.close(by=source_agent, reason="superseded")
        block = HostBlock(
            id=self._new_id(),
            kind=kind,
            tag=tag,
            source_agent=source_agent,
            target_agent=target_agent,
            node_run_key=node_run_key,
            round=round,
            payload_ref=payload_ref,
            snapshot_sha256=snapshot_sha256,
            status="open",
        )
        self.blocks.append(block)
        return block

    def open_rework(self, *, target_agent: str, node_run_key: str, source_agent: str, feedback_path: str, round: int) -> HostBlock:
        return self.open_block(
            KIND_REWORK,
            target_agent=target_agent,
            node_run_key=node_run_key,
            source_agent=source_agent,
            payload_ref=feedback_path,
            round=round,
        )

    def open_check_failure(
        self, *, target_agent: str, node_run_key: str, source_agent: str, feedback_path: str, round: int
    ) -> HostBlock:
        return self.open_block(
            KIND_CHECK_FAILURE,
            target_agent=target_agent,
            node_run_key=node_run_key,
            source_agent=source_agent,
            payload_ref=feedback_path,
            round=round,
        )

    def close_rework_and_check_failures(self, *, by: str, reason: str) -> list[str]:
        closed: list[str] = []
        for block in self.blocks:
            if block.kind in (KIND_REWORK, KIND_CHECK_FAILURE) and block.status == "open":
                block.close(by=by, reason=reason)
                closed.append(block.id)
        return closed

    def consume_inbound_blocks(self, agent: str, node_run_key: str, kinds: tuple[str, ...] = (KIND_RESULT,)) -> list[str]:
        consumed: list[str] = []
        for block in self.blocks:
            if (
                block.status == "open"
                and block.target_agent == agent
                and block.node_run_key == node_run_key
                and block.kind in kinds
            ):
                block.status = "consumed"
                consumed.append(block.id)
        return consumed

    def open_blocks_for_agent(self, agent: str, node_run_key: str) -> list[HostBlock]:
        return [
            b
            for b in self.blocks
            if b.status == "open" and b.target_agent == agent and b.node_run_key == node_run_key
        ]

    def to_state(self) -> tuple[list[dict], dict]:
        return [asdict(b) for b in self.blocks], self.review.to_dict()