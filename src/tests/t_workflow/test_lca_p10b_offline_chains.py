"""Run both report workflows against a scripted runtime and the real work tools."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import pytest
import yaml

from backend.workflow.config import load_workflow
from backend.workflow.events import EventLog
from backend.workflow.inject import Injector
from backend.workflow.pi_driver import PiDriver
from backend.workflow.revisions import rev_path
from backend.workflow.runner import Runner
from backend.workflow.work_record import build_work_record
from harness.tools.lca_harness.main import Work, submit
from harness.tools.lca_harness.tools.render import render
from harness.tools.lca_harness.tools.scaffold import scaffold
from harness.tools.lca_harness.tools.validate import validate
from tests.t_workflow.conftest import REPO
from tests.t_workflow.test_acceptance import PLAN, proj  # noqa: F401 - fixture
from tests.t_workflow.test_pi_driver import FakeRuntime, MODEL
from tests.t_workflow.test_revise import REVISE

REVIEW_TOOLS = {"submit", "spec_inspect", "spec_validate"}
SLOTS = {"report_json", "report_md", "calc_plan", "results", "raw_dir"}


def _write_fixture(work, source, folder, rev=0):
    art = Path(work.context["artifacts_root"])
    for path in source.rglob("*"):
        if path.is_file():
            rel = (Path(folder) / path.relative_to(source)).as_posix()
            target = work.guard.write_target(art / rev_path(rel, rev))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())


def _report_writer(work, slots, payload):
    art = Path(work.context["artifacts_root"])
    rev = work.context["node_rev"]
    case = "rev1" if rev else "full"
    tests = work.root / "harness/specs/lca-report/tests"
    if rev:
        for rel in ("report/lca_report.json", "report/raw/a.json"):
            with pytest.raises(PermissionError):
                work.guard.write_target(art / rel)
    assert set(work.visible) == REVIEW_TOOLS | {"spec_scaffold", "spec_render"}
    assert set(slots) == SLOTS
    path = Path(scaffold(work, "report_json")["path"])
    assert path == art / slots["report_json"]
    assert path.read_bytes() == (tests.parent / "template/report.skeleton.json").read_bytes()
    with pytest.raises(FileExistsError):
        scaffold(work, "report_json")
    _write_fixture(work, tests / "valid" / case, "report")
    markdown = Path(render(work, "report_md")["path"])
    assert markdown == art / slots["report_md"]
    assert markdown.read_bytes() == (tests / f"render_golden/{case}.md").read_bytes()
    checked = validate(work, payload)
    assert checked["ok"] and checked["findings"] == [], checked
    assert not Path(work.env["WORKFLOW_REJECTIONS_FILE"]).exists()


def _report_review(work, slots, payload):
    assert set(work.visible) == REVIEW_TOOLS
    assert set(slots) == SLOTS
    assert validate(work, subject="node_produces")["ok"]
    # Simulate an external change after delivery, outside reviewer permissions.
    for slot, rel in slots.items():
        path = Path(work.context["artifacts_root"]) / rel
        if slot == "raw_dir":
            path = path / "a.json"
        original = path.read_bytes()
        try:
            path.write_bytes(original + b" ")
            rejected = submit(payload)
            assert not rejected["accepted"], (slot, rejected)
            expected = "render_mismatch" if slot == "report_md" else "review_digest_mismatch"
            assert expected in {item["code"] for item in rejected["findings"]}, (slot, rejected)
        finally:
            path.write_bytes(original)


class WorkflowRuntime(FakeRuntime):
    def request(self, method, params=None, *, timeout=0):
        reply = super().request(method, params, timeout=timeout)
        if method != "session.run_turn":
            return reply
        key = params["session_key"]
        launch = next(p["launch_spec"] for _, p in reversed(self.calls)
                      if p.get("launch_spec", {}).get("session_key") == key)
        if launch["node"] == "preflight":
            return reply
        with patch.dict(os.environ, launch["mcp_bindings"]["lca_harness"]["env"]):
            work = Work()
            kind = launch["node"].removeprefix("lca-").removesuffix("-revise")
            slots = {p["output"]: p["path"] for p in work.context["node_produces"]}
            if work.context["is_writer"]:
                payload = dict(status="done", summary="ok", artifacts=list(slots.values()))
                if kind == "report":
                    _report_writer(work, slots, payload)
                else:
                    _write_fixture(work, work.root / f"harness/specs/lca-{kind}/tests/valid",
                                   kind, work.context["node_rev"])
            else:
                payload = dict(verdict="approve", summary="ok")
                if kind == "report":
                    _report_review(work, slots, payload)
            result = submit(payload)
            assert result["accepted"], result
        return reply


@pytest.fixture
def project(proj, monkeypatch):
    monkeypatch.setenv("OPENLCA_IPC_PORT", "1")
    for name in ("lca_harness", "control_openlca", "_adapter", "shared"):
        src = REPO / "harness/tools" / name
        if src.is_dir():
            shutil.copytree(src, proj / "harness/tools" / name, dirs_exist_ok=True)
    return proj


def _run(root, workflow):
    wf, nodes = load_workflow(root, workflow)
    driver = PiDriver(root, MODEL, runtime=WorkflowRuntime())
    runner = Runner(root, wf, nodes, driver, prompt_builder=Injector(root))
    plans = {wf.plan_file: PLAN["main_plan.md"]} if workflow == "full-lca" else REVISE
    return runner.run(plans=plans)


def _assert_report_audit(root, node, rev):
    ws = root / "workspace"
    key = node + (f"@rev{rev}" if rev else "")
    record = json.loads((ws / "runs" / key / "render_record.json").read_bytes())
    path = ws / "artifacts" / rev_path("report/lca_report.md", rev)
    body, tail = path.read_bytes().rsplit(b"<!-- harness-render ", 1)
    assert record == {**json.loads(tail.removesuffix(b" -->\n")), "slot": "report_md", "path": str(path)}
    assert record["body_sha256"] == hashlib.sha256(body).hexdigest()
    assert not list((ws / "artifacts").rglob("*.render.json"))
    for rows in (EventLog(ws).read(), build_work_record(ws)["steps"]):
        events = [row for row in rows if row.get("node") == node]
        assert {"session_ready", "render", "submit", "host_checks"} <= {row["kind"] for row in events}
        assert {row.get("outcome") for row in events if row["kind"] == "submit"} == {"done", "approve"}


def _completed(root, name):
    result = _run(root, name)
    assert result == "completed", (root / "workspace/runs/_run/manifest.json").read_text()


def test_full_lca_report_chain(project):
    _completed(project, "full-lca")
    _assert_report_audit(project, "lca-report", 0)


def test_revise_lca_report_chain(project):
    _completed(project, "full-lca")
    art = project / "workspace/artifacts"
    originals = {p: p.read_bytes() for p in art.rglob("*") if p.is_file()}
    _completed(project, "revise-lca")
    assert {p: p.read_bytes() for p in originals} == originals
    _assert_report_audit(project, "lca-report-revise", 1)


def test_old_markdown_alone_fails_report_preflight(project):
    _completed(project, "full-lca")
    folder = project / "workspace/artifacts/report"
    for file in folder.iterdir():
        if file.is_dir():
            shutil.rmtree(file)
        elif file.name != "lca_report.md":
            file.unlink()
    assert (folder / "lca_report.md").is_file()
    assert _run(project, "revise-lca") == "failed"
    run = project / "workspace/runs/lca-report-revise@rev1"
    status = json.loads((run / "status.json").read_bytes())
    assert status["status"] == "error" and "report/lca_report.json" in status["error"]
    assert not (run / "executor").exists()


@pytest.mark.parametrize("revise", [False, True], ids=["full", "revise"])
def test_report_three_way_merge(tmp_path, revise):
    node = "lca-report-revise" if revise else "lca-report"
    ours = REPO / f"harness/workflows/nodes/{node}.yaml"
    text = ours.read_text()
    current = yaml.safe_load(text)
    start, end = text.index("produces:"), text.index("inject:")
    base = text[:start] + "produces:\n  - {spec: harness/specs/lca-report.yaml, path: report/lca_report.md}\n" + text[end:]
    base = base.replace("inject: [", "inject: [rules/delivery/status.yaml, ")
    if revise:
        base = base.replace("report/lca_report.json, report/results.json, report/lca_report.md, report/raw]",
                            "report/lca_report.md]")
    theirs = base.replace("agents:\n", "agents:\n  orchestrator: orchestrator\n")
    before, other = yaml.safe_load(base), yaml.safe_load(theirs)
    keys = {k for k in before if before[k] != current[k]}
    assert keys == ({"produces", "inject", "requires"} if revise else {"produces", "inject"})
    assert {k for k in before if before[k] != other[k]} == {"agents"}
    paths = [tmp_path / side for side in ("ours", "base", "theirs")]
    for path, data in zip(paths, [text, base, theirs]):
        path.write_text(data)
    merged = subprocess.run(["git", "merge-file", "-p", *paths], cwd=tmp_path,
                            capture_output=True, text=True, check=True)
    assert yaml.safe_load(merged.stdout) == {**current, "agents": other["agents"]}
