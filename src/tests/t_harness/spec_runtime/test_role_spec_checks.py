"""P4: substantive receipt package checks (offline)."""
from __future__ import annotations

from pathlib import Path

from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.api import CheckContext, GateResult, ReviewView
from harness.tools.shared.spec_runtime.receipt_checks import run_outcome_checks

REPO = Path(__file__).resolve().parents[4]


def _ctx(**kw) -> CheckContext:
    base = CheckContext(
        mode="host",
        purpose="submit",
        workspace=REPO / "workspace",
        artifacts_root=REPO / "workspace" / "artifacts",
        node=None,
        spec=None,
        specs={},
        outputs={},
        outcome=kw.pop("outcome", None),
        submit=kw.pop("submit", None),
        outputs_digest=kw.pop("outputs_digest", "digest-a"),
        pending_redo=kw.pop("pending_redo", None),
        review=kw.pop("review", ReviewView(mode="review", target_digest="digest-a")),
    )
    for k, v in kw.items():
        setattr(base, k, v)
    return base


def test_orchestrate_task_well_formed_accepts_absent_task():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    ctx = _ctx(outcome="assign_executor", submit={"status": "assign_executor"})
    assert run_outcome_checks(REPO, spec, "assign_executor", ctx) == []


def test_orchestrate_task_rejects_bad_goal():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    ctx = _ctx(
        outcome="assign_executor",
        submit={"status": "assign_executor", "task": {"goal": ""}},
    )
    findings = run_outcome_checks(REPO, spec, "assign_executor", ctx)
    assert any(f.code == "task_malformed" for f in findings)


def test_orchestrate_task_rejects_oversized_goal():
    spec = load_spec(REPO, "harness/specs/orchestrate")
    big = "x" * 4001
    ctx = _ctx(outcome="assign_reviewer", submit={"status": "assign_reviewer", "task": {"goal": big}})
    findings = run_outcome_checks(REPO, spec, "assign_reviewer", ctx)
    assert any("goal" in f.msg for f in findings)


def _approve_ctx(**kw) -> CheckContext:
    ctx = _ctx(outcome="approve", submit={"verdict": "approve"}, **kw)
    ctx._gate_cache["review_approve"] = GateResult(block_count=0)
    return ctx


def test_review_approve_passes_when_target_digest_matches():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    ctx = _approve_ctx(
        review=ReviewView(mode="review", target_digest="digest-a"),
        outputs_digest="digest-a",
    )
    assert run_outcome_checks(REPO, spec, "approve", ctx) == []


def test_review_approve_rejects_digest_mismatch():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    ctx = _approve_ctx(
        review=ReviewView(mode="review", target_digest="digest-a"),
        outputs_digest="digest-b",
    )
    findings = run_outcome_checks(REPO, spec, "approve", ctx)
    assert any(f.code == "review_digest_mismatch" for f in findings)


def test_review_approve_rejects_missing_target_digest():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    for review in (None, ReviewView(mode="review", target_digest=""), ReviewView(mode="review")):
        ctx = _approve_ctx(review=review, outputs_digest="digest-a")
        findings = run_outcome_checks(REPO, spec, "approve", ctx)
        assert any(f.code == "review_digest_missing" for f in findings), (
            f"expected missing digest rejection, review={review!r}"
        )


def test_review_approve_while_pending_redo():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    ctx = _ctx(outcome="approve", submit={"verdict": "approve"}, pending_redo={"status": "redo_upstream"})
    findings = run_outcome_checks(REPO, spec, "approve", ctx)
    assert any(f.code == "approve_while_redo_pending" for f in findings)


def test_review_approve_requires_gate_clean():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    ctx = _ctx(outcome="approve", submit={"verdict": "approve"})
    ctx._gate_cache["review_approve"] = GateResult(
        block_count=1,
        items=[],
    )
    findings = run_outcome_checks(REPO, spec, "approve", ctx)
    assert any(f.code == "review_approve_blocked" for f in findings)


def test_review_redo_precondition():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    ctx = _ctx(outcome="approve_redo_upstream", submit={"verdict": "approve_redo_upstream"})
    findings = run_outcome_checks(REPO, spec, "approve_redo_upstream", ctx)
    assert any(f.code == "redo_not_requested" for f in findings)


def test_review_issues_well_formed_rejects_empty_where():
    spec = load_spec(REPO, "harness/specs/review-verdict")
    ctx = _ctx(
        outcome="reject",
        submit={"verdict": "reject", "issues": [{"where": "", "problem": "p", "expected": "e"}]},
    )
    findings = run_outcome_checks(REPO, spec, "reject", ctx)
    assert any(f.code == "issues_malformed" for f in findings)


def test_exec_handoff_note_rejects_blank():
    spec = load_spec(REPO, "harness/specs/exec-handoff")
    ctx = _ctx(outcome="done", submit={"status": "done", "summary": "ok", "handoff": "   "})
    findings = run_outcome_checks(REPO, spec, "done", ctx)
    assert any(f.code == "handoff_malformed" for f in findings)