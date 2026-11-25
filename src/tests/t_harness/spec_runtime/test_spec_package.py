"""P2: strict spec-package loading and conflict scan (§5.4)."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.workflow.config import ConfigError, load_spec
from harness.tools.shared.spec_runtime.package import (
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
    assert "package_hash" not in type(spec).model_fields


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


def test_conflict_scan_deterministic():
    roots = [FIXTURES / "dual_presence"]
    assert scan_spec_id_conflicts(REPO, roots) == scan_spec_id_conflicts(REPO, roots)


def test_conflict_scan_tests_tree_ignored(tmp_path: Path):
    """Differences only under tests/ or .pyc must not count as conflicting content."""

    def write_pkg(base: Path, tests_extra: str) -> None:
        pkg = base / "same-body"
        pkg.mkdir(parents=True)
        (pkg / "spec.yaml").write_text(
            "id: same-body\nformat: spec-package/v1\n"
            "delivery:\n  form: receipt\n"
            "submit:\n  template: template/submit.schema.json\n  route_field: status\n"
            "prompt: prompt.md\nchecks:\n  - entry: checks/always_ok.py:check\n",
            encoding="utf-8",
        )
        (pkg / "prompt.md").write_text("p", encoding="utf-8")
        (pkg / "template").mkdir()
        (pkg / "template/submit.schema.json").write_text("{}", encoding="utf-8")
        (pkg / "checks").mkdir()
        (pkg / "checks/always_ok.py").write_text("def check(*a, **k):\n    return []\n", encoding="utf-8")
        (pkg / "tests").mkdir()
        (pkg / "tests" / "extra.txt").write_text(tests_extra, encoding="utf-8")
        (pkg / "__pycache__").mkdir()
        (pkg / "__pycache__/junk.pyc").write_bytes(b"\x00")

    root = tmp_path
    write_pkg(root / "a", "a")
    write_pkg(root / "b", "b")
    errors = scan_spec_id_conflicts(root, [root / "a", root / "b"])
    assert errors == []


def test_render_package_variable():
    from backend.workflow.config import render_package_text

    text = "path={{outputs.main}}"
    out = render_package_text(text, "fixture", {"outputs.main": "out/main.json"})
    assert out == "path=out/main.json"