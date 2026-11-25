"""Outcome projection (§3.6.3 step 9) — pure plan + commit."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, get_args

from backend.workflow import layout

if TYPE_CHECKING:
    from harness.tools.shared.spec_runtime.submit_evaluate import Decision

OutcomeFlag = Literal["delivers", "escape", "review", "forward", "redo_request"]
OUTCOME_FLAGS = get_args(OutcomeFlag)
REVIEW_REJECT = "reject"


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
    elif review_flag == REVIEW_REJECT:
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


def plan_results_delivery(
    *,
    workspace: Path,
    node_id: str,
    node_run_key: str,
    agent: str,
    round_no: int,
    payload: dict[str, Any],
    results_area: str,
    spec_id: str,
    edge_to: str | None,
    forward: dict[str, Any] | None,
) -> dict[str, Any]:
    """Snapshot a results-form deliverable and open a ``result`` host block for the consumer."""
    from harness.tools.shared.spec_runtime.forms import _resolve_result_path

    patch: dict[str, Any] = {}
    resolved = _resolve_result_path(str(payload.get("result_path") or ""), results_area=results_area)
    if resolved is None or not resolved.is_file():
        return patch
    raw_bytes = resolved.read_bytes()
    body_bytes = raw_bytes
    if forward and isinstance(forward.get("fields"), list):
        extra = {k: payload[k] for k in forward["fields"] if k in payload and k != "result_path"}
        if extra:
            try:
                base = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(base, dict):
                    base["_forward"] = extra
                    body_bytes = json.dumps(base, ensure_ascii=False, indent=2).encode("utf-8")
            except json.JSONDecodeError:
                body_bytes = json.dumps({"result": raw_bytes.decode("utf-8", errors="replace"), "forward": extra}, ensure_ascii=False, indent=2).encode(
                    "utf-8"
                )
    digest = hashlib.sha256(body_bytes).hexdigest()
    snap = layout.result_snapshot_path(workspace, node_run_key, round_no, agent, digest[:8])
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_bytes(body_bytes)
    entry = {
        "agent": agent,
        "spec_id": spec_id,
        "snapshot_path": snap.relative_to(workspace).as_posix(),
        "sha256": digest,
        "round": int(round_no),
        "source_path": str(resolved),
    }
    patch["results_row"] = entry
    target = edge_to or ""
    payload_ref = snap.relative_to(workspace).as_posix()
    patch["result_block"] = {
        "kind": "result",
        "target_agent": target,
        "node_run_key": node_run_key,
        "source_agent": agent,
        "payload_ref": payload_ref,
        "round": int(round_no),
        "tag": (forward or {}).get("tag") or "result",
        "snapshot_sha256": digest,
    }
    return patch


def commit(state: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(state)
    for key, val in patch.items():
        out[key] = val
    return out