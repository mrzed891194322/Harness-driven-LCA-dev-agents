"""Reference uploads land in .local/input-staging (D25); fresh copy goes to workspace/input/."""
from pathlib import Path

from backend.services.plan_form import (
    delete_reference,
    list_references,
    save_references,
    save_reference_type,
)
from backend.workflow.input_copy import copy_inputs_for_run, ensure_staging_dirs


def test_reference_type_storage_and_input_copy(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    ws = root / "workspace"
    ws.mkdir(parents=True)
    (ws / "artifacts").mkdir()
    ensure_staging_dirs(root)
    (root / ".local/plan/main_plan.yaml").write_text("plan\n", encoding="utf-8")
    (root / "harness/knowledge").mkdir(parents=True)
    (root / "harness/knowledge/fixed.md").write_text("std\n", encoding="utf-8")
    (root / "harness/workflows/full-lca").mkdir(parents=True)
    # Minimal workflow package so copy_inputs can load (or catch and skip referenced copy)
    # Use a stub: copy_inputs_for_run needs load_workflow — install minimal package.
    from tests.t_workflow.conftest import make_spec, make_workflow, make_node

    make_spec(root)
    make_workflow(root, "full-lca", nodes={"n1": {}})
    # overwrite plan_file
    import yaml
    wf = root / "harness/workflows/full-lca/workflow.yaml"
    data = yaml.safe_load(wf.read_text())
    data["plan_file"] = "main_plan.yaml"
    wf.write_text(yaml.safe_dump(data), encoding="utf-8")

    save_references(root, [("kb.md", b"k")], ["knowledge"])
    save_references(root, [("bom.xlsx", b"b")], ["bom"])
    save_references(root, [("lci.csv", b"l")], ["lci"])

    rows = list_references(root)
    assert {r["name"]: r["type"] for r in rows} == {
        "kb.md": "knowledge",
        "bom.xlsx": "bom",
        "lci.csv": "lci",
    }
    # staging paths, not harness/knowledge
    assert (root / ".local/input-staging/knowledge/kb.md").read_bytes() == b"k"
    assert not (root / "harness/knowledge/inputs/kb.md").exists()

    save_reference_type(root, "kb.md", "bom")
    assert any(r["name"] == "kb.md" and r["type"] == "bom" for r in list_references(root))
    assert (root / ".local/input-staging/bom/kb.md").is_file()

    copied = copy_inputs_for_run(root, ws, workflow_id="full-lca", plan_file="main_plan.yaml")
    assert (ws / "input/knowledge/uploads").exists() or copied["bom"] >= 1
    assert (ws / "input/bom/bom.xlsx").is_file()
    assert (ws / "input/bom/kb.md").is_file()
    assert (ws / "input/lci/lci.csv").is_file()
    assert (ws / "input/knowledge/standard/fixed.md").is_file()
    assert not (ws / "artifacts/bom/references").exists()

    delete_reference(root, "lci.csv", ref_type="lci")
    assert not any(r["name"] == "lci.csv" for r in list_references(root))
    assert (root / ".local/input-staging/bom/bom.xlsx").is_file()  # staging persists
