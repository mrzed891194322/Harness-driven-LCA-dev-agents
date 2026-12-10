"""results view (v6): per-node message rows and revise rev files listed next to originals (temp dirs only)."""

import json
from pathlib import Path

from backend.workflow.results import Results


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")


def test_node_messages_and_rev_files(tmp_path: Path) -> None:
    runs = tmp_path / "workspace/runs"
    _w(runs / "_run/manifest.json", {"status": "running", "current_node": "b", "workflow": "wf",
                                     "nodes": [{"id": "b", "key": "b"}, {"id": "a", "key": "a"}]})
    _w(runs / "wf/a/status.json", {"status": "passed"})
    _w(runs / "wf/a/messages/001-orchestrator-to-writer.json",
       {"seq": 1, "from": "orchestrator", "to": "writer", "intent": "dispatch", "body": "写"})
    _w(runs / "wf/a/messages/002-reviewer-to-orchestrator.json",
       {"seq": 2, "from": "reviewer", "to": "orchestrator", "intent": "review", "body": "ok",
        "verdict": {"decision": "allow_submit"}})
    _w(runs / "wf/b/status.json", {"status": "running"})
    _w(runs / "wf/b/messages/001-writer-to-orchestrator.json",
       {"seq": 1, "from": "writer", "to": "orchestrator", "intent": "blocked", "body": "x", "reason": "缺数据"})
    _w(tmp_path / "workspace/artifacts/report/report.md", "# r")
    _w(tmp_path / "workspace/artifacts/plan/main_plan.md", "# plan")
    _w(tmp_path / "workspace/artifacts/report/report.rev1.md", "# rev1")

    out = Results(tmp_path).results()

    assert out["manifest"]["current_node"] == "b"
    rows = [(h["node"], h["agent"], h["to"], h["attempt"], h["status"]) for h in out["handoffs"]]
    assert rows == [
        ("b", "writer", "orchestrator", 1, "blocked"),
        ("a", "orchestrator", "writer", 1, "dispatch"),
        ("a", "reviewer", "orchestrator", 2, "allow_submit"),
    ]
    assert out["handoffs"][0]["status_reason"] == "缺数据"
    assert out["handoffs"][1]["node_status"] == "passed"
    assert out["handoffs"][0]["name"] == "runs/wf/b/messages/001-writer-to-orchestrator.json"
    cats = {a["path"]: a.get("category") for a in out["artifacts"]}
    assert cats["workspace/artifacts/report/report.rev1.md"] == "deliverable"
    assert cats["workspace/artifacts/report/report.md"] == "deliverable"
    assert "workspace/artifacts/plan/main_plan.md" not in cats


def test_run_files_are_intermediate(tmp_path):
    from backend.workflow.results import _list_workspace_artifacts
    (tmp_path / "artifacts" / "bom").mkdir(parents=True)
    (tmp_path / "artifacts" / "bom" / "bom.md").write_text("x")
    (tmp_path / "runs" / "full-lca" / "lca-bom" / "writer").mkdir(parents=True)
    (tmp_path / "runs" / "full-lca" / "lca-bom" / "writer" / "notes.md").write_text("{}")
    (tmp_path / "runs" / "full-lca" / "lca-bom" / "status.json").write_text("{}")
    cats = {a["path"]: a.get("category") for a in _list_workspace_artifacts(tmp_path)}
    assert cats["workspace/artifacts/bom/bom.md"] == "deliverable"
    assert cats["workspace/runs/full-lca/lca-bom/status.json"] == "work"
    assert all(c for c in cats.values())


def test_final_deliverables_only_bom_lci_report(tmp_path):
    from backend.workflow.results import _list_workspace_artifacts
    art = tmp_path / "artifacts"
    (art / "bom").mkdir(parents=True)
    (art / "bom" / "bom.json").write_text("{}")
    (art / "mapping" / "LCI").mkdir(parents=True)
    (art / "mapping" / "mapping.json").write_text("{}")
    (art / "mapping" / "LCI" / "x.json").write_text("{}")
    (art / "report").mkdir(parents=True)
    (art / "report" / "lca_report.md").write_text("# r")
    (art / "calculation-plan.json").write_text("{}")
    cats = {a["path"]: a.get("category") for a in _list_workspace_artifacts(tmp_path)}
    assert cats["workspace/artifacts/bom/bom.json"] == "deliverable"
    assert cats["workspace/artifacts/mapping/mapping.json"] == "deliverable"
    assert cats["workspace/artifacts/mapping/LCI/x.json"] == "deliverable"
    assert cats["workspace/artifacts/report/lca_report.md"] == "deliverable"
    assert cats["workspace/artifacts/calculation-plan.json"] == "work"
