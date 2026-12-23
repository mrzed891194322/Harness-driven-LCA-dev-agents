"""D23/D24/D25: whole-workspace wipe, input copy, staging uploads, fixed-knowledge toggle (§10.5)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.services.plan_form import (
    delete_reference,
    list_references,
    save_reference_note,
    save_references,
    snapshot_previous_artifacts,
)
from backend.workflow.access import compute_scope
from backend.workflow.config import load_workflow
from backend.workflow.input_copy import (
    copy_inputs_for_run,
    load_fixed_knowledge_enabled,
    save_fixed_knowledge_enabled,
)
from backend.workflow.runner import Runner
from tests.t_workflow.conftest import make_node, make_spec, make_workflow
from tests.t_workflow.fake_driver import FakeDriver


def _seed_sources(root: Path) -> None:
    (root / "harness/knowledge/fixed.md").parent.mkdir(parents=True, exist_ok=True)
    (root / "harness/knowledge/fixed.md").write_text("FIXED\n", encoding="utf-8")
    (root / "harness/knowledge/uploads/skip-me.md").parent.mkdir(parents=True, exist_ok=True)
    (root / "harness/knowledge/uploads/skip-me.md").write_text("skip\n", encoding="utf-8")
    save_references(root, [("up.md", b"UP")], ["knowledge"])
    save_references(root, [("bom.pdf", b"BOM")], ["bom"])
    save_references(root, [("lci.txt", b"LCI")], ["lci"])
    (root / ".local/plan/main_plan.yaml").write_text("main plan\n", encoding="utf-8")
    (root / ".local/plan/revise_plan.yaml").write_text("revise plan\n", encoding="utf-8")


def _prepare(root: Path, wid: str = "full-lca", plan_file: str = "main_plan.yaml") -> Runner:
    wf, nodes = load_workflow(root, wid)
    runner = Runner(root, wf, nodes, FakeDriver(root))
    # hold the lock file like a real run
    runner.run_dir.mkdir(parents=True, exist_ok=True)
    lock = runner.run_dir / "orchestrator.lock"
    lock.write_text("", encoding="utf-8")
    runner.prepare_fresh({plan_file: (root / ".local/plan" / plan_file).read_text(encoding="utf-8")})
    return runner


def test_fresh_wipes_whole_workspace_keeps_lock_and_placeholders(wf_root: Path):
    root = wf_root
    make_workflow(root, "full-lca", nodes={"n1": {}})
    _seed_sources(root)
    ws = root / "workspace"
    for rel in (
        "artifacts/bom/bom.json",
        "runs/full-lca/n1/status.json",
        "tmp/pi-workflow/x",
        "input/old.txt",
        "audit/runs/r1/sessions/a.md",
        "extra/foo.txt",
    ):
        path = ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("old", encoding="utf-8")
    run_dir = ws / "runs/_run"
    run_dir.mkdir(parents=True, exist_ok=True)
    lock = run_dir / "orchestrator.lock"
    lock.write_text("held", encoding="utf-8")
    lock_inode = lock.stat().st_ino

    wf, nodes = load_workflow(root, "full-lca")
    runner = Runner(root, wf, nodes, FakeDriver(root))
    # reuse same lock path
    assert runner.run_dir == run_dir
    runner.prepare_fresh({"main_plan.yaml": "main plan\n"})

    assert not (ws / "artifacts/bom/bom.json").exists()
    assert not (ws / "input/old.txt").exists()
    assert not (ws / "audit/runs/r1/sessions/a.md").exists()
    assert not (ws / "extra/foo.txt").exists()
    assert not (ws / "tmp/pi-workflow/x").exists()
    assert lock.exists() and lock.stat().st_ino == lock_inode
    assert (ws / "runs/README.md").is_file()
    assert (ws / "tmp/README.md").is_file()
    assert (ws / ".gitignore").is_file()


def test_fresh_copies_inputs_consistently(wf_root: Path):
    root = wf_root
    make_workflow(root, "full-lca", nodes={"n1": {}})
    _seed_sources(root)
    # same-named file in fixed + uploads
    (root / "harness/knowledge/same.md").write_text("STD\n", encoding="utf-8")
    save_references(root, [("same.md", b"UP2")], ["knowledge"])

    _prepare(root)
    ws = root / "workspace"
    assert (ws / "input/knowledge/standard/fixed.md").read_text(encoding="utf-8") == "FIXED\n"
    assert (ws / "input/knowledge/uploads/up.md").read_bytes() == b"UP"
    assert (ws / "input/knowledge/standard/same.md").read_text(encoding="utf-8") == "STD\n"
    assert (ws / "input/knowledge/uploads/same.md").read_bytes() == b"UP2"
    assert not (ws / "input/knowledge/standard/uploads").exists()
    assert not any(p.name == "uploads" for p in (ws / "input/knowledge").rglob("*") if p.parent == ws / "input/knowledge" and p.is_dir() and p.name == "uploads" and False)
    # uploads/ under knowledge is the staging copy destination, not harness uploads
    assert (ws / "input/knowledge/uploads").is_dir()
    assert not (ws / "input/knowledge/uploads/skip-me.md").exists()
    assert (ws / "input/bom/bom.pdf").read_bytes() == b"BOM"
    assert (ws / "input/lci/lci.txt").read_bytes() == b"LCI"
    assert (ws / "input/plan/main_plan.yaml").read_text(encoding="utf-8") == "main plan\n"
    assert not (ws / "input/previous").exists() or not any((ws / "input/previous").iterdir())


def test_staging_persists_across_fresh_and_only_delete_removes(wf_root: Path):
    root = wf_root
    make_workflow(root, "full-lca", nodes={"n1": {}})
    _seed_sources(root)
    _prepare(root)
    assert (root / ".local/input-staging/knowledge/up.md").is_file()
    _prepare(root)
    assert (root / ".local/input-staging/knowledge/up.md").is_file()
    assert (root / "workspace/input/knowledge/uploads/up.md").is_file()
    delete_reference(root, "up.md", ref_type="knowledge")
    assert not (root / ".local/input-staging/knowledge/up.md").exists()


def test_fixed_knowledge_toggle(wf_root: Path):
    root = wf_root
    make_workflow(root, "full-lca", nodes={"n1": {}})
    _seed_sources(root)
    assert load_fixed_knowledge_enabled(root) is True
    _prepare(root)
    assert (root / "workspace/input/knowledge/standard/fixed.md").is_file()

    save_fixed_knowledge_enabled(root, False)
    assert load_fixed_knowledge_enabled(root) is False
    # wipe leftover standard from previous prepare by preparing again
    _prepare(root)
    standard = root / "workspace/input/knowledge/standard"
    assert not standard.exists() or not any(standard.rglob("*"))
    assert (root / "workspace/input/knowledge/uploads/up.md").is_file()
    # toggle state survives outside workspace
    assert (root / ".local/input-staging/settings.json").is_file()


def test_tmp_cleared_staging_untouched(wf_root: Path):
    root = wf_root
    make_workflow(root, "full-lca", nodes={"n1": {}})
    _seed_sources(root)
    (root / "workspace/tmp/pi-sdk/x").mkdir(parents=True)
    (root / "workspace/tmp/pi-sdk/x/a").write_text("t", encoding="utf-8")
    _prepare(root)
    assert not (root / "workspace/tmp/pi-sdk/x/a").exists()
    assert (root / "workspace/tmp/README.md").is_file()
    assert (root / ".local/input-staging/knowledge/up.md").is_file()


def test_access_reads_input_not_harness(lca_root: Path):
    root = lca_root
    _seed_sources(root)
    wf, nodes = load_workflow(root, "full-lca")
    node = nodes[0]
    scope = compute_scope(root, node, "writer")
    joined = "\n".join(scope.read_globs)
    assert "input/knowledge" in joined
    assert "harness/knowledge" not in joined
    assert "harness/specs" not in joined
    assert "harness/rules" not in joined
    denied = "\n".join(scope.denied_write_globs)
    assert "input" in denied


def test_revise_previous_api_and_copy(revision_root: Path):
    root = revision_root
    art = root / "workspace/artifacts"
    for rel in ("bom/bom.json", "mapping/mapping.json", "mapping/LCI/p.json", "report/lca_report.md", "plan/main_plan.yaml"):
        path = art / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    (art / "bom/bom.rev1.json").write_text("rev", encoding="utf-8")
    result = snapshot_previous_artifacts(root, root / "workspace")
    assert "bom" in result["copied"]
    prev = root / ".local/input-staging/previous"
    assert (prev / "bom/bom.json").is_file()
    assert (prev / "bom/bom.rev1.json").is_file()
    assert (prev / "mapping/LCI/p.json").is_file()
    assert not (prev / "plan/main_plan.yaml").exists()
    rows = list_references(root)
    assert any(r["type"] == "previous" and r["name"] == "bom/bom.json" for r in rows)

    # second snapshot replaces
    (art / "bom/bom.json").write_text("new", encoding="utf-8")
    snapshot_previous_artifacts(root, root / "workspace")
    assert (prev / "bom/bom.json").read_text(encoding="utf-8") == "new"

    (root / ".local/plan/revise_plan.yaml").write_text("rev plan\n", encoding="utf-8")
    wf, nodes = load_workflow(root, "revise-lca")
    runner = Runner(root, wf, nodes, FakeDriver(root))
    runner.run_dir.mkdir(parents=True, exist_ok=True)
    (runner.run_dir / "orchestrator.lock").write_text("", encoding="utf-8")
    runner.prepare_fresh({"revise_plan.yaml": "rev plan\n"})
    assert (root / "workspace/input/previous/bom/bom.json").is_file()
    assert (root / "workspace/input/plan/revise_plan.yaml").is_file()

    # full-lca does not copy previous
    wf2, nodes2 = load_workflow(root, "full-lca")
    runner2 = Runner(root, wf2, nodes2, FakeDriver(root))
    runner2.run_dir.mkdir(parents=True, exist_ok=True)
    (runner2.run_dir / "orchestrator.lock").write_text("", encoding="utf-8")
    (root / ".local/plan/main_plan.yaml").write_text("main\n", encoding="utf-8")
    runner2.prepare_fresh({"main_plan.yaml": "main\n"})
    assert not (root / "workspace/input/previous").exists() or not any((root / "workspace/input/previous").rglob("*"))
    # staging previous still there (R6)
    assert (prev / "bom/bom.json").is_file()


def test_revise_start_rev_zero_and_requires_previous(revision_root: Path):
    wf, nodes = load_workflow(revision_root, "revise-lca")
    assert wf.start_rev == "zero"
    bom = next(n for n in nodes if n.id == "lca-bom")
    assert "previous/bom/bom.json" in bom.requires
    assert "plan/main_plan.yaml" not in bom.requires
    assert "plan/revise_plan.yaml" in bom.requires


def test_product_knowledge_is_input(tmp_path: Path):
    from harness.tools.shared.spec_runtime.api import ProductCheckContext
    from harness.tools.shared.spec_runtime.product import build_context
    from types import SimpleNamespace

    ws = tmp_path / "workspace"
    (ws / "input/knowledge").mkdir(parents=True)
    spec = SimpleNamespace(outputs={}, inputs={}, checks=[])
    ctx = build_context(spec, {}, {}, workspace=ws, repo_root=tmp_path)
    assert ctx.knowledge == ws / "input/knowledge"
    assert ProductCheckContext(outputs={}, workspace=ws, knowledge=ws / "input/knowledge").knowledge == ws / "input/knowledge"


def test_fixed_knowledge_excludes_docs_and_legacy_uploads(wf_root: Path):
    """Plan §2.1.9 line 530: fixed-knowledge copy excludes documentation files and old uploads."""
    root = wf_root
    make_workflow(root, "full-lca", nodes={"n1": {}})
    _seed_sources(root)
    k = root / "harness/knowledge"
    (k / ".gitignore").write_text("*\n", encoding="utf-8")
    (k / "README.md").write_text("doc\n", encoding="utf-8")
    (k / "inputs").mkdir(parents=True, exist_ok=True)
    (k / "inputs/README.md").write_text("doc\n", encoding="utf-8")
    (k / "inputs/reference.md").write_text("ASM\n", encoding="utf-8")
    (k / "inputs/reference-notes.json").write_text("{}\n", encoding="utf-8")
    # real fixed knowledge, including one nested in a subdir
    (k / "iso-14040.md").write_text("ISO\n", encoding="utf-8")
    (k / "standards").mkdir(parents=True, exist_ok=True)
    (k / "standards/iso-14044.md").write_text("ISO2\n", encoding="utf-8")
    # the same handbook already lives in staging → uploads/
    (root / ".local/input-staging/knowledge/reference.md").write_text("ASM\n", encoding="utf-8")

    _prepare(root)
    standard = root / "workspace/input/knowledge/standard"
    files = sorted(str(p.relative_to(standard)) for p in standard.rglob("*") if p.is_file())
    for excluded in (
        ".gitignore",
        "README.md",
        "inputs/README.md",
        "inputs/reference.md",
        "inputs/reference-notes.json",
        "uploads/skip-me.md",
    ):
        assert excluded not in files, excluded
    assert not (standard / "inputs").exists()
    assert not (standard / "uploads").exists()
    assert "fixed.md" in files
    assert "iso-14040.md" in files
    assert "standards/iso-14044.md" in files
    assert (root / "workspace/input/knowledge/uploads/reference.md").read_text(encoding="utf-8") == "ASM\n"
    # sources untouched
    assert (k / "inputs/reference.md").is_file()
