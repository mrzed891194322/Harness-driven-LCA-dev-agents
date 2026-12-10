"""v6 closed-set ownership and extension neutrality lint."""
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
    for owner, *_ in mod.CLOSED.values():
        path = tmp_path / owner
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / owner, path)
    pkg = tmp_path / "harness/specs/fresh"
    pkg.mkdir(parents=True)
    (pkg / "spec.yaml").write_text("id: fresh\nkind: product\noutputs: {fresh_slot: {role: authority}}\n")
    wf = tmp_path / "harness/workflows/my-wf"
    (wf / "nodes/my-node/agents").mkdir(parents=True)
    (wf / "workflow.yaml").write_text("id: my-wf\nnodes: [my-node]\n")
    (wf / "nodes/my-node/node.yaml").write_text("id: my-node\n")
    for a in ("orchestrator", "drafter"):
        (wf / f"nodes/my-node/agents/{a}.yaml").write_text("kind: worker\n")
    return mod, tmp_path


@pytest.mark.parametrize("rel,literal", [
    ("src/backend/workflow/new.py", "fresh"), ("src/backend/workflow/node_graph.py", "fresh_slot"),
    ("harness/tools/shared/spec_runtime/x.py", "my-wf"), ("harness/tools/harness_control/y.py", "my-node"),
    ("src/backend/workflow/z.py", "drafter"),
])
def test_user_content_literal_in_host_code_fails(mini, rel, literal):
    mod, root = mini
    probe = root / rel
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(f'MARKER = "{literal}"\n')
    assert any(rel in e and literal in e for e in mod.lint(root))


def test_kinds_and_reserved_names_are_not_user_literals(mini):
    mod, root = mini
    lits = mod.user_literals(root)
    assert "orchestrator" not in lits and "results" not in lits and {"drafter", "my-node", "fresh"} <= lits


def test_pi_runtime_literal_fails(mini):
    mod, root = mini
    ts = root / "src/pi-runtime/src/demo.ts"
    ts.parent.mkdir(parents=True)
    ts.write_text('const x = "fresh";\n')
    assert any("demo.ts" in e for e in mod.lint(root))


def test_stale_baseline_entry_fails(mini):
    mod, root = mini
    baseline = root / mod.BASELINE
    baseline.parent.mkdir(parents=True)
    baseline.write_text("src/backend/workflow/new.py:fresh:2\n")
    (root / "src/backend/workflow/new.py").write_text('VALUE = "fresh"\n')
    assert any("stale" in e and "found 1" in e for e in mod.lint(root))


def test_duplicate_and_extended_closed_set(mini):
    mod, root = mini
    (root / "src/backend/workflow/other.py").write_text(
        'T = ("done", "failed", "blocked", "redo_upstream")\nK = Literal["orchestrator", "worker", "boss"]\n')
    errors = mod.lint(root)
    assert any("duplicate closed set TERMINALS" in e for e in errors)
    assert any("extends AGENT_KINDS" in e for e in errors)


def test_retired_layout_dir_fails(mini):
    mod, root = mini
    (root / "harness/workflows/orchestrations").mkdir(parents=True)
    assert any("retired v5 layout" in e for e in mod.lint(root))
