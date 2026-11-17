"""Connection-error classification shared by the driver and the batch circuit.

Confirmed connection errors are transport drops only. Authentication, quota,
capacity, gateway 5xx, and timeouts stay out of the flow-level retry and the
batch connection circuit, even when the same text also mentions a disconnect.
"""
from __future__ import annotations

import re

AUTH_RE = re.compile(
    r"\b(401|403)\b|api[_ ]?key|unauthori[sz]ed|authentication|expired",
    re.I,
)
CONNECTION_RE = re.compile(
    r"connection error|ECONNRESET|ECONNREFUSED|EAI_AGAIN|socket hang up|fetch failed",
    re.I,
)
# A hit here blocks the *new* flow retry and the batch circuit. It does not
# change the existing RPC retry predicate (is_connection_error).
_NOT_CONFIRMED_RE = re.compile(
    r"\b(401|403)\b|unauthori[sz]ed|api[_ ]?key|authentication|forbidden|"
    r"\b429\b|rate.?limit|too many requests|quota|RESOURCE_EXHAUSTED|"
    r"capacity|overloaded|"
    r"\b50[234]\b|service unavailable|"
    r"timed? ?out|ETIMEDOUT",
    re.I,
)


def is_auth_error(text: str) -> bool:
    return bool(text and AUTH_RE.search(text))


def is_connection_error(text: str) -> bool:
    """RPC retry predicate. Unchanged: connection drop, not auth."""
    return bool(text) and not is_auth_error(text) and bool(CONNECTION_RE.search(text))


def is_confirmed_connection_error(text: str) -> bool:
    """True only for a connection drop that is not auth, quota, capacity, or timeout.

    Mixed text such as ``Connection error`` plus ``429`` is not confirmed.
    """
    if not is_connection_error(text):
        return False
    return _NOT_CONFIRMED_RE.search(text) is None


def connection_failure_excerpt(status: dict | None) -> str:
    """Reason and node error text only. Event payloads are not scanned."""
    if not isinstance(status, dict):
        return ""
    parts = [str(status.get("reason") or "")]
    nodes = status.get("nodes") or []
    if isinstance(nodes, list):
        for node in nodes:
            if isinstance(node, dict):
                parts.append(str(node.get("error") or ""))
                parts.append(str(node.get("reason") or ""))
    return "\n".join(part for part in parts if part)


def is_terminal_connection_failure(status: dict | None, *, success: bool, rate_limit: bool) -> bool:
    """A finished case failed because of a confirmed connection drop.

    A completed case, a mid-run blip that still finished, and any 429/quota
    row are not terminal connection failures.
    """
    if success or rate_limit:
        return False
    return is_confirmed_connection_error(connection_failure_excerpt(status))
