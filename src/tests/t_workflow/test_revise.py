"""revise-lca (I-45): rev files next to untouched originals, N allocation, latest-read, resume reuse (temp dirs)."""
from __future__ import annotations

import json

import pytest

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
    return Runner(root, wf, nodes, driver, prompt_builder=Injector(root))


def _agent(root, script=None):
    return FakeDriver(root, script, content=lca_content(root))


def _revs(root):
    m = json.loads((root / "workspace/runs/_run/manifest.json").read_text(encoding="utf-8"))
    return {n["id"]: n["rev"] for n in m["nodes"]}


def _originals():
    v = REPO / "harness/specs"
    files = {"bom/bom.json": (v / "lca-bom/tests/valid/bom.json").read_text(encoding="utf-8"),
             "bom/bom.md": (v / "lca-bom/tests/valid/bom.md").read_text(encoding="utf-8"),
             "mapping/mapping.json": (v / "lca-mapping/tests/valid/mapping.json").read_text(encoding="utf-8"),
             "plan/main_plan.yaml": "# 计划\n"}
    for p in (v / "lca-mapping/tests/valid/LCI").rglob("*"):
        if p.is_file():
            files["mapping/LCI/" + p.relative_to(v / "lca-mapping/tests/valid/LCI").as_posix()] = p.read_text(encoding="utf-8")
    return {**files, **report_files(REPO, 0)}


def _previous_full_run(root):
    write_files(root / "workspace/artifacts", _originals())
    run = root / "workspace/runs/_run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "manifest.json").write_text(json.dumps({"workflow": "full-lca", "status": "completed", "run_id": "r0"}),
                                       encoding="utf-8")


def _assert_originals(art):
    for rel, text in _originals().items():
        assert (art / rel).read_text(encoding="utf-8") == text, rel
    assert not (art / "previous").exists()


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
    """O6: revise-lca reuses the node ids of full-lca; runs dirs and model keys carry the workflow."""
    wf, nodes = load_workflow(lca_root, "revise-lca")
    assert wf.plan_file == "revise_plan.yaml" and wf.start_rev == "next" and wf.max_redos == 1
    assert [(n.id, n.title) for n in nodes] == [("lca-bom", "清单修订"), ("lca-mapping", "映射修订"),
                                                ("lca-report", "报告修订")]
    _, full = load_workflow(lca_root, "full-lca")
    assert [n.id for n in full] == [n.id for n in nodes]
    assert {n.run_path for n in full}.isdisjoint({n.run_path for n in nodes})
    assert nodes[2].agent("writer").tools == ["control_openlca"]


def test_revise_writes_rev_files_and_allocates_n(lca_root):
    proj = lca_root
    _previous_full_run(proj)
    art = proj / "workspace/artifacts"
    assert _runner(proj, _agent(proj)).run(plans=REVISE) == "completed"
    _assert_originals(art)
    assert (art / "bom/bom.rev1.json").is_file() and (art / "mapping/mapping.rev1.json").is_file()
    assert (art / "mapping/LCI.rev1/processes/p1.json").is_file() and (art / "report/lca_report.rev1.md").is_file()
    assert _revs(proj) == {"lca-bom": 1, "lca-mapping": 1, "lca-report": 1}
    assert (proj / "workspace/runs/revise-lca/lca-bom@rev1/status.json").is_file()
    rev1 = (art / "bom/bom.rev1.json").read_text(encoding="utf-8")
    d2 = _agent(proj)
    assert _runner(proj, d2).run(plans=REVISE) == "completed"
    _assert_originals(art)
    assert (art / "bom/bom.rev1.json").read_text(encoding="utf-8") == rev1
    assert (art / "bom/bom.rev2.json").is_file() and (art / "report/lca_report.rev2.md").is_file()
    # latest-read: mapping rev2 reads this run's bom rev2 and its own previous rev1 as inputs
    map_prompt = next(p for c, p in zip(d2.calls, d2.prompts) if c[0] == "lca-mapping@rev2" and c[1] == "mapper")
    assert f"{art}/bom/bom.rev2.json" in map_prompt and f"{art}/mapping/mapping.rev1.json" in map_prompt


def test_revise_scope_denies_originals(lca_root):
    proj = lca_root
    _previous_full_run(proj)
    art = proj / "workspace/artifacts"
    _, nodes = load_workflow(proj, "revise-lca")
    node = revisions.at_rev(art, nodes[1], revisions.next_rev(art, nodes[1]))
    ex = compute_scope(proj, node, "mapper")
    assert f"{art}/mapping/mapping.json" in ex.denied_write_globs and f"{art}/mapping/LCI/**" in ex.denied_write_globs
    assert f"{art}/plan/**" in ex.denied_write_globs
    assert f"{art}/mapping/mapping.rev1.json" in ex.write_globs and f"{art}/mapping/LCI.rev1/**" in ex.write_globs
    assert f"{art}/mapping/**" not in ex.write_globs  # O7: no parent-directory grant
    assert node.produces.slots == {"mapping_json": "mapping/mapping.rev1.json", "lci_dir": "mapping/LCI.rev1"}


def test_resume_reuses_same_n(lca_root):
    proj = lca_root
    _previous_full_run(proj)
    art = proj / "workspace/artifacts"
    stop = TurnResult(submit=None, aborted=True, abort_reason="timeout")
    assert _runner(proj, _agent(proj, {("lca-mapping", "mapper"): [stop]})).run(plans=REVISE) == "failed"
    assert (art / "bom/bom.rev1.json").is_file()
    (art / "mapping/mapping.rev1.json").write_text("half", encoding="utf-8")
    d2 = _agent(proj)
    assert _runner(proj, d2).run(resume=True) == "completed"
    assert d2.calls[0][0] == "lca-mapping@rev1"  # bom passed: skipped
    assert _revs(proj)["lca-mapping"] == 1
    assert json.loads((art / "mapping/mapping.rev1.json").read_text(encoding="utf-8"))
    assert not (art / "mapping/mapping.rev2.json").exists() and not (art / "bom/bom.rev2.json").exists()
    _assert_originals(art)


def test_revise_without_previous_run_fails_preflight(lca_root):
    d = FakeDriver(lca_root)
    assert _runner(lca_root, d).run(plans=REVISE) == "failed"
    assert d.calls == []
    st = json.loads((lca_root / "workspace/runs/revise-lca/lca-bom@rev1/status.json").read_text(encoding="utf-8"))
    assert st["status"] == "error" and "bom/bom.json" in st["error"] and "main_plan.yaml" in st["error"]


def test_yaml_cannot_set_rev(lca_root):
    p = lca_root / "harness/workflows/revise-lca/nodes/lca-bom/node.yaml"
    p.write_text(p.read_text(encoding="utf-8") + "rev: 3\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_workflow(lca_root, "revise-lca")
