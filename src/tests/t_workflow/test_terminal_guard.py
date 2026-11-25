"""P5: review state stale semantics (kernel for terminal guard)."""
from __future__ import annotations

from backend.workflow.host_blocks import ReviewState


def test_review_state_stale_after_rejection():
    rs = ReviewState(status="approved", approved_digest="aaa")
    rs.status = "stale"
    assert rs.approved_digest == "aaa"
    assert rs.status == "stale"