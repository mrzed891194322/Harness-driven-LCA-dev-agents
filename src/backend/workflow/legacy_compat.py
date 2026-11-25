"""Whitelist-only legacy literals (§3.8.5)."""
from __future__ import annotations

from backend.workflow.config import Node

_ASSIGN_SUMMARY_NODES = frozenset({
    "lci-triage-01",
    "lci-triage-04",
    "lci-mapping-01",
    "lci-mapping-04",
})


def remember_assign_summary(
    node: Node,
    agent: str,
    submit: dict,
    *,
    executor_attempt: int = 0,
    prior_feedback: str = "",
) -> str | None:
    """HEAD ``_remember_assign_summary``: T2/T3 orchestrator ``assign_executor`` summary stash."""
    if node.id not in _ASSIGN_SUMMARY_NODES:
        return None
    if agent != "orchestrator" or submit.get("status") != "assign_executor":
        return None
    summary = str(submit.get("summary") or "").strip()
    if not summary:
        return None
    prior = str(prior_feedback or "").strip()
    if executor_attempt < 1 and not prior:
        return None
    block = "编排者派工说明：\n" + summary
    if block in prior:
        return None
    return f"{prior}\n\n{block}".strip() if prior else block