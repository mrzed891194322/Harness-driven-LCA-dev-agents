"""/harness read-only viewer: rules / specs / workflow packages, fields + raw, load errors with file and line."""

import shutil
from pathlib import Path

from backend.workflow.harness_view import harness_view

REPO = Path(__file__).resolve().parents[3]


def _copy(tmp_path: Path) -> Path:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    for rel in ("rules", "specs", "workflows", "tools"):
        shutil.copytree(REPO / "harness" / rel, tmp_path / "harness" / rel, ignore=ignore)
    return tmp_path


def test_real_harness_loads_clean(tmp_path: Path) -> None:
    out = harness_view(_copy(tmp_path))
    assert [s["id"] for s in out["sections"]] == ["rules", "specs", "workflows"]
    assert out["errors"] == 0, [f["error"] for s in out["sections"] for f in s["files"] if f["error"]]
    by = {s["id"]: {f["path"]: f for f in s["files"]} for s in out["sections"]}
    assert "harness/workflows/full-lca/workflow.yaml" in by["workflows"]
    orch = by["workflows"]["harness/workflows/full-lca/nodes/lca-bom/agents/orchestrator.yaml"]
    assert orch["fields"]["kind"] == "orchestrator" and orch["group"] == "full-lca/lca-bom/agents"
    assert any(f["group"] == "full-lca/nodes" for f in by["workflows"].values())
    assert any(f["group"] == "global" for f in by["rules"].values())
    assert "harness/specs/lca-bom/spec.yaml" in by["specs"]


def test_errors_carry_file_and_line(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    (root / "harness/rules/global/99-bad.yaml").write_text(
        "title: x\ndescription: y\nprompt: |\n  hi {{nope}}\n", encoding="utf-8")
    node = root / "harness/workflows/full-lca/nodes/lca-bom/node.yaml"
    node.write_text(node.read_text(encoding="utf-8") + "tools: [x]\n", encoding="utf-8")
    out = harness_view(root)
    files = {f["path"]: f for s in out["sections"] for f in s["files"]}
    bad = files["harness/rules/global/99-bad.yaml"]
    assert "nope" in bad["error"]["message"] and "99-bad.yaml" in bad["error"]["message"]
    broken = files["harness/workflows/full-lca/nodes/lca-bom/node.yaml"]
    assert broken["error"] and "tools" in broken["error"]["message"] and broken["error"]["line"]
    assert out["errors"] >= 2
