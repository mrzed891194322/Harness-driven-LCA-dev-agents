from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "src/scripts/dev/lint_spec_neutrality.py"


def _load_lint():
    spec = importlib.util.spec_from_file_location("lint_spec_neutrality", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_lint_spec_neutrality_clean():
    subprocess.run([sys.executable, str(SCRIPT)], cwd=REPO, check=True)


@pytest.fixture
def mini(tmp_path):
    mod = _load_lint()
    for owner, _, _ in mod.CLOSED.values():
        path = tmp_path / owner
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / owner, path)
    pkg = tmp_path / ".benchmark/demo/harness/specs/fresh"
    pkg.mkdir(parents=True)
    (pkg / "spec.yaml").write_text("id: fresh\nsubmit: {outcomes: {publish: {}}}\n")
    return mod, tmp_path


@pytest.mark.parametrize("rel,literal", [
    ("src/backend/workflow/new.py", "fresh"), ("src/backend/workflow/node_graph.py", "publish"),
    ("harness/tools/shared/spec_runtime/legacy.py", "fresh"), ("src/pi-runtime/src/demo.ts", "publish"),
])
def test_lint_new_forbidden_literal_fails(mini, rel, literal):
    mod, root = mini
    probe = root / rel
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(f'MARKER = "{literal}"\n')
    assert any(rel in e and literal in e for e in mod.lint(root))


def test_lint_stale_baseline_entry_fails(mini):
    mod, root = mini
    baseline = root / mod.BASELINE
    baseline.parent.mkdir(parents=True)
    baseline.write_text("src/backend/workflow/config.py:fresh:2\n")
    (root / "src/backend/workflow/config.py").write_text('VALUE = "fresh"\n')
    assert any("stale" in e and "found 1" in e for e in mod.lint(root))


def test_duplicate_and_extended_closed_set(mini):
    mod, root = mini
    (root / "src/backend/workflow/config.py").write_text(
        'TERMINALS = ("done",)\nNewForm = Literal["workspace", "novel"]\n'
    )
    errors = mod.lint(root)
    assert any("duplicate closed set TERMINALS" in e for e in errors)
    assert any("extends DELIVERY_FORMS" in e for e in errors)


def test_host_authorized_extra_spec_root(mini, monkeypatch):
    from backend.workflow import layout

    mod, root = mini
    monkeypatch.setattr(layout, "_EXTRA_SPEC_SCAN_DIRS", [Path("local-specs")])
    package = root / "local-specs/extra"
    package.mkdir(parents=True)
    (package / "spec.yaml").write_text("id: extra\nsubmit: {outcomes: {deliver_extra: {}}}\n")
    (root / "src/backend/workflow/extension.py").write_text('ROUTE = "deliver_extra"\n')
    assert any("extension.py" in error and "deliver_extra" in error for error in mod.lint(root))
