"""Outcome projection (§3.6.3 step 9) — pure plan + commit."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from harness.tools.shared.spec_runtime.submit_evaluate import Decision


def plan(
    state_view: dict[str, Any],
    decision: Decision,
    outcome_meta: dict[str, Any] | None,
    payload: dict[str, Any],
    *,
    agent: str = "",
    submit_sha256: str = "",
) -> dict[str, Any]:
    """Return patch for review / pending_redo / host_blocks (step 9 projection)."""
    patch: dict[str, Any] = {}
    if not decision.ok or not outcome_meta:
        return patch
    review = deepcopy(state_view.get("review") or {})
    pending_redo = state_view.get("pending_redo")
    if outcome_meta.get("redo_request"):
        pending_redo = {"agent": agent, "submit": dict(payload), "submit_sha256": submit_sha256}
        review["mode"] = "redo"
    elif outcome_meta.get("delivers"):
        pending_redo = None
    review_flag = outcome_meta.get("review")
    if review_flag == "approve":
        review["status"] = "approved"
        review["approved_digest"] = state_view.get("outputs_digest")
    elif review_flag == "reject":
        review["status"] = "rejected"
        review["approved_digest"] = None
        if pending_redo is not None or (state_view.get("review") or {}).get("mode") == "redo":
            pending_redo = None
            review["mode"] = "review"
            review["status"] = "rejected"
    elif review.get("status") in (None, "none", "pending") and outcome_meta.get("review"):
        pass
    if not outcome_meta.get("redo_request") and decision.edge in ("reviewer",) and review_flag is None:
        digest = state_view.get("outputs_digest")
        if digest:
            review["mode"] = "review"
            review["status"] = "pending"
            review["target_digest"] = digest
            review["approved_digest"] = None
    patch["review"] = review
    patch["pending_redo"] = pending_redo
    return patch


def commit(state: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(state)
    for key, val in patch.items():
        out[key] = val
    return out