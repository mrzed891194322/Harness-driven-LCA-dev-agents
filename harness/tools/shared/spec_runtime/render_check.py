"""Derived render consistency checks (§3.11 — stub until P10)."""
from __future__ import annotations

from harness.tools.shared.spec_runtime.api import CheckContext, Finding


def render_consistency(_ctx: CheckContext, _render_name: str) -> list[Finding]:
    """P3: no product packages declare render yet."""
    return []