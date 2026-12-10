"""Lint harness spec check scripts (§3.6.4)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "src/scripts/dev/lint_spec_checks.py"


def test_lint_spec_checks_clean():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

def test_i8_rules_reject_role_state_and_environment(tmp_path):
    checks = tmp_path / "s/checks"
    checks.mkdir(parents=True)
    (checks / "c.py").write_text(
        "import os\n\n\ndef check(ctx):\n    a = ctx.agent\n    b = ctx.outputs\n    c = os.environ.get('X')\n"
        "    return []\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPT), "--root", str(tmp_path)], cwd=REPO,
                          capture_output=True, text=True)
    assert proc.returncode == 1
    assert "ctx.agent is not a ProductCheckContext field" in proc.stderr
    assert "os.environ" in proc.stderr and "ctx.outputs" not in proc.stderr
