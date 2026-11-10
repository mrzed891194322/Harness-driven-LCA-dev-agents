"""OAuth login session event ordering must not mark done before ok/error are set."""

from __future__ import annotations

from backend.services.auth_login_service import _LoginSession


def test_finished_event_does_not_mark_done_before_worker() -> None:
    session = _LoginSession("login-1", "xai")
    session.push("finished", {})
    assert session.done is False
    assert session.ok is None

    with session.lock:
        session.ok = True
        session.done = True
    assert session.done is True
    assert session.ok is True


def test_failed_event_marks_done_with_error() -> None:
    session = _LoginSession("login-2", "xai")
    session.push("failed", {"message": "xAI device code expired"})
    assert session.done is True
    assert session.ok is False
    assert session.error == "xAI device code expired"
