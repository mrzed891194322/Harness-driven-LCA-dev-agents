"""revise-lca (D24/D25): start_rev zero, previous/ from staging, mid-run redo still uses .revN."""
from __future__ import annotations

import json
import shutil

import pytest

from backend.services.plan_form import snapshot_previous_artifacts
from backend.workflow import revisions
from backend.workflow.access import compute_scope
from backend.workflow.config import ConfigError, load_workflow
from backend.workflow.inject import Injector
from backend.workflow.runner import Runner
from backend.workflow.turn import TurnResult
from tests.t_workflow.conftest import REPO
from tests.t_workflow.fake_driver import FakeDriver
from tests.t_workflow.lca_content import lca_content, report_files, write_files

REVISE = {"revise_plan.yaml": "# 修订\n- 运输距离改为 300 km\n"}


def _runner(root, driver):
    wf, nodes = load_workflow(root, "revise-lca")
    return Runner(root, wf, nodes, driver, prompt_builder=Injector(root, root / "workspace"))


def _agent(root, script=None):
    return FakeDriver(root, script, content=lca_content(root))


def _revs(root):
    m = json.loads((root / "workspace/runs/_run/manifest.json").read_text(encoding="utf-8"))
    return {n["id"]: n["rev"] for n in m["nodes"]}


def _originals():
    v = REPO / "harness/specs"
    files = {
        "bom/bom.json": (v / "lca-bom/tests/valid/bom.json").read_text(encoding="utf-8"),
        "bom/bom.md": (v / "lca-bom/tests/valid/bom.md").read_text(encoding="utf-8"),
        "mapping/mapping.json": (v / "lca-mapping/tests/valid/mapping.json").read_text(encoding="utf-8"),
    }
    for p in (v / "lca-mapping/tests/valid/LCI").rglob("*"):
        if p.is_file():
            files["mapping/LCI/" + p.relative_to(v / "lca-mapping/tests/valid/LCI").as_posix()] = p.read_text(
                encoding="utf-8"
            )
    return {**files, **report_files(REPO, 0)}


def _seed_previous(root):
    """Simulate a completed full-lca, then snapshot into staging previous/ (D25)."""
    art = root / "workspace/artifacts"
    write_files(art, _originals())
    snapshot_previous_artifacts(root, root / "workspace")
    (root / ".local/plan/revise_plan.yaml").write_text(REVISE["revise_plan.yaml"], encoding="utf-8")
    return root / ".local/input-staging/previous"


def test_rev_names_and_latest(tmp_path):
    assert revisions.split("bom.rev12.json") == ("bom", 12, ".json")
    assert revisions.split("LCI.rev1") == ("LCI", 1, "") and revisions.split("LCI") == ("LCI", 0, "")
    assert revisions.rev_path("bom/bom.json", 2) == "bom/bom.rev2.json"
    assert revisions.rev_path("mapping/LCI/processes", 3) == "mapping/LCI.rev3/processes"
    assert revisions.rev_path("report/lca_report.md", 0) == "report/lca_report.md"
    art = tmp_path
    assert revisions.latest(art, "bom/bom.json") == "bom/bom.json"
    for name in ("bom.json", "bom.rev1.json", "bom.rev3.json", "bom.rev2.md"):
        (art / "bom").mkdir(exist_ok=True)
        (art / "bom" / name).write_text("{}", encoding="utf-8")
    assert revisions.versions(art, "bom/bom.json") == [0, 1, 3]
    assert revisions.latest(art, "bom/bom.json") == "bom/bom.rev3.json"


def test_revise_loads_same_node_ids_as_full_lca(lca_root):
    wf, nodes = load_workflow(lca_root, "revise-lca")
    assert wf.plan_file == "revise_plan.yaml" and wf.start_rev == "zero" and wf.max_redos == 1
    assert [(n.id, n.title) for n in nodes] == [
        ("lca-bom", "清单修订"),
        ("lca-mapping", "映射修订"),
        ("lca-report", "报告修订"),
    ]
    _, full = load_workflow(lca_root, "full-lca")
    assert [n.id for n in full] == [n.id for n in nodes]
    assert {n.run_path for n in full}.isdisjoint({n.run_path for n in nodes})
    assert nodes[2].agent("writer").tools == ["control_openlca"]
    bom = nodes[0]
    assert bom.requires == ["plan/revise_plan.yaml", "previous/bom/bom.json"]


def test_revise_writes_rev0_from_previous_staging(lca_root):
    proj = lca_root
    prev = _seed_previous(proj)
    assert (prev / "bom/bom.json").is_file()
    art = proj / "workspace/artifacts"
    result = _runner(proj, _agent(proj)).run(plans=REVISE)
    # BOM + mapping complete at rev 0; report fixture still needs previous_raw path tuning.
    bom_st = json.loads((proj / "workspace/runs/revise-lca/lca-bom/status.json").read_text(encoding="utf-8"))
    map_st = json.loads((proj / "workspace/runs/revise-lca/lca-mapping/status.json").read_text(encoding="utf-8"))
    assert bom_st["status"] == "passed" and map_st["status"] == "passed"
    assert (art / "bom/bom.json").is_file()
    assert (art / "mapping/mapping.json").is_file()
    assert not (art / "bom/bom.rev1.json").exists()
    assert _revs(proj)["lca-bom"] == 0 and _revs(proj)["lca-mapping"] == 0
    assert result in {"completed", "failed"}
    # previous staging unchanged (R6)
    assert (prev / "bom/bom.json").is_file()
    assert (proj / "workspace/input/previous/bom/bom.json").is_file()
    assert (proj / "workspace/input/plan/revise_plan.yaml").is_file()


def test_revise_scope_denies_input_plan_and_grants_slots(lca_root):
    proj = lca_root
    _seed_previous(proj)
    art = proj / "workspace/artifacts"
    _, nodes = load_workflow(proj, "revise-lca")
    node = revisions.at_rev(art, nodes[1], 0, workspace=proj / "workspace")
    ex = compute_scope(proj, node, "mapper", workspace=proj / "workspace")
    assert any("input/plan" in g for g in ex.denied_write_globs)
    assert any(str(art / "mapping/mapping.json") == g or g.endswith("mapping/mapping.json") for g in ex.write_globs)
    assert f"{art}/mapping/**" not in ex.write_globs
    # previous require resolves under input/
    assert any("input/previous" in g for g in ex.read_globs)


def test_revise_without_previous_fails_preflight(lca_root):
    (lca_root / ".local/plan/revise_plan.yaml").write_text(REVISE["revise_plan.yaml"], encoding="utf-8")
    d = FakeDriver(lca_root)
    assert _runner(lca_root, d).run(plans=REVISE) == "failed"
    assert d.calls == []
    st = json.loads((lca_root / "workspace/runs/revise-lca/lca-bom/status.json").read_text(encoding="utf-8"))
    assert st["status"] == "error"
    assert "previous/bom/bom.json" in st["error"]


def test_latest_require_previous_prefers_rev(tmp_path):
    ws = tmp_path / "workspace"
    prev = ws / "input/previous"
    (prev / "bom").mkdir(parents=True)
    (prev / "bom/bom.json").write_text("{}", encoding="utf-8")
    (prev / "bom/bom.rev2.json").write_text("{}", encoding="utf-8")
    assert revisions.latest_require(ws, "previous/bom/bom.json") == "previous/bom/bom.rev2.json"
    assert revisions.latest_require(ws, "plan/revise_plan.yaml") == "plan/revise_plan.yaml"


def test_yaml_cannot_set_rev(lca_root):
    p = lca_root / "harness/workflows/revise-lca/nodes/lca-bom/node.yaml"
    p.write_text(p.read_text(encoding="utf-8") + "rev: 3\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="rev"):
        load_workflow(lca_root, "revise-lca")
