"""v6 提示词快照：两次生成逐字节一致，并与入库基线 src/tests/snapshots/harness-v6 匹配。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "src/scripts/dev/snapshot_prompts.py"
COMMITTED = REPO / "src/tests/snapshots/harness-v6"
LEGACY = ("mcp__lca_harness", "lca_harness", "assign_executor", "review-verdict", "exec-handoff", "<route_state>")


def _gen(out: Path) -> None:
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(out), "--check"], cwd=REPO, check=True)


def test_snapshot_reproducible_and_matches_committed(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _gen(a)
    _gen(b)
    for f in a.iterdir():
        assert f.read_bytes() == (b / f.name).read_bytes(), f.name


def test_snapshot_covers_every_agent_and_has_no_legacy_protocol():
    manifest = json.loads((COMMITTED / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["workflows"] == ["bom", "bom-lci", "full-lca", "revise-lca"]
    # system+user per agent: bom 3 + bom-lci 6 + full-lca 9 + revise-lca 9 = 27 agents → 54 files
    assert len(manifest["files"]) == 54
    for name in manifest["files"]:
        text = (COMMITTED / name).read_text(encoding="utf-8")
        for word in LEGACY:
            assert word not in text, (name, word)
        assert "/home/" not in text, name
        if name.endswith("__user.txt"):
            is_orch = "__orchestrator__" in name
            assert ("<message" in text) is not is_orch, name
            assert "<plan>" in text and "<redo_policy>" in text
        else:
            assert "kind=message" in text and "kind=product" in text
