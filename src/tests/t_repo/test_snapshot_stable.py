"""P0 提示词快照：两次生成逐字节一致，并与入库基线匹配。"""
from __future__ import annotations

import filecmp
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "src/scripts/dev/snapshot_prompts.py"
COMMITTED = REPO / "src/tests/snapshots/head-50662373"


def _run_snapshot(out: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=600,
    )


def test_snapshot_generation_is_deterministic(tmp_path: Path):
    a = tmp_path / "gen_a"
    b = tmp_path / "gen_b"
    for out in (a, b):
        proc = _run_snapshot(out)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    left = sorted(f.name for f in a.iterdir() if f.is_file())
    right = sorted(f.name for f in b.iterdir() if f.is_file())
    assert left == right
    for name in left:
        assert filecmp.cmp(a / name, b / name, shallow=False), name


@pytest.mark.skipif(not COMMITTED.is_dir(), reason="committed snapshot tree missing")
def test_snapshot_matches_committed_baseline(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    committed_names = {p.name for p in COMMITTED.iterdir() if p.is_file()}
    fresh_names = {p.name for p in out.iterdir() if p.is_file()}
    assert committed_names == fresh_names
    for name in sorted(committed_names):
        c = COMMITTED / name
        f = out / name
        if not filecmp.cmp(c, f, shallow=False):
            ch = hashlib.sha256(c.read_bytes()).hexdigest()
            fh = hashlib.sha256(f.read_bytes()).hexdigest()
            pytest.fail(f"snapshot drift {name}: committed={ch} fresh={fh}")