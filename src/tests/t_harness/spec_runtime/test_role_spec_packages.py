"""v6: role specs are gone (D5/D6); only product packages and the single message package remain."""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[4]


def test_role_spec_packages_removed():
    for retired in ("orchestrate", "review-verdict", "exec-handoff"):
        assert not (REPO / "harness/specs" / retired).exists()
    assert not list((REPO / "harness/specs").glob("*.yaml"))  # no single-file legacy specs
    kinds = sorted(p.parent.name for p in (REPO / "harness/specs").glob("*/spec.yaml"))
    assert kinds == ["lca-analysis", "lca-bom", "lca-mapping", "lca-report", "message"]
