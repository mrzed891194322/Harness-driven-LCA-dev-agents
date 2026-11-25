"""P4: product role packages load (§5.6)."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.workflow.config import load_spec

REPO = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize("pkg_id", ["orchestrate", "review-verdict", "exec-handoff"])
def test_role_package_loads(pkg_id: str):
    spec = load_spec(REPO, f"harness/specs/{pkg_id}")
    assert spec.format == "package"
    assert spec.form == "receipt"
    assert spec.prompt_status is None
    assert spec.prompt_template.strip() and spec.usage_template.strip()
    assert spec.checks