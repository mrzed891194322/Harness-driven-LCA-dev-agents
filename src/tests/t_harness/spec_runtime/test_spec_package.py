"""P2: strict spec-package loading and conflict scan (§5.4)."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.workflow.config import ConfigError, load_spec
from harness.tools.shared.spec_runtime.package import (
    canonical_package_hash,
    load_spec_package,
    resolve_package_dir,
    scan_spec_id_conflicts,
)

REPO = Path(__file__).resolve().parents[4]
FIXTURES = REPO / "src/tests/fixtures/specs"


def test_load_pkg_workspace_ok():
    rel = "src/tests/fixtures/specs/pkg_workspace_ok"
    spec = load_spec(REPO, rel)
    assert spec.format == "package"
    assert spec.form == "workspace"
    assert set(spec.outputs) == {"main", "extra"}
    assert spec.package_hash
    assert spec.rules_hash


def test_load_pkg_receipt_ok():
    spec = load_spec_package(REPO, FIXTURES / "pkg_receipt_ok")
    assert spec.form == "receipt"


@pytest.mark.parametrize(
    "name,needle",
    [
        ("pkg_unknown_field", "unknown fields"),
        ("pkg_escape_path", "no '..'"),
        ("pkg_bad_skeleton", "skeleton"),
        ("pkg_render_tamper", "sha256 mismatch"),
        ("pkg_missing_checks_entry", "needs entry"),
        ("pkg_receipt_with_delivers", "must not set delivers"),
        ("pkg_no_escape", "cannot declare delivers"),
        ("pkg_shared_rule_no_suffix", ".yaml"),
    ],
)
def test_negative_packages(name: str, needle: str):
    pkg = FIXTURES / name
    with pytest.raises(ConfigError, match=needle):
        load_spec_package(REPO, pkg)


def test_path_priority_prefers_explicit_dir():
    rel = "src/tests/fixtures/specs/pkg_priority_a"
    resolved = resolve_package_dir(REPO, rel)
    assert resolved == FIXTURES / "pkg_priority_a"


def test_dual_presence_conflict():
    errors = scan_spec_id_conflicts(REPO, [FIXTURES / "dual_presence"])
    assert any("conflict-id" in e for e in errors)


def test_package_hash_stable():
    pkg = FIXTURES / "pkg_workspace_ok"
    h1 = canonical_package_hash(pkg)
    h2 = canonical_package_hash(pkg)
    assert h1 == h2


def test_render_package_variable():
    from backend.workflow.config import render_package_text

    text = "path={{outputs.main}}"
    out = render_package_text(text, "fixture", {"outputs.main": "out/main.json"})
    assert out == "path=out/main.json"