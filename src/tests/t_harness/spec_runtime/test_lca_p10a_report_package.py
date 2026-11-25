"""New-format report package, deterministic rendering and end-to-end gates."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest
import yaml

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow import layout
from backend.workflow.config import ConfigError, load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.pi_driver import PiDriver
from backend.workflow.revisions import at_rev
from backend.workflow.submit_archive import archive_submit
from backend.workflow.turn import TurnRequest, TurnResult
from harness.tools.mcp.harness_work.main import Work, submit
from harness.tools.mcp.harness_work.tools.render import render
from harness.tools.mcp.harness_work.tools.scaffold import scaffold
from harness.tools.mcp.harness_work.tools.validate import validate
from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.package import load_spec_package
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate
from harness.tools.shared.spec_runtime.submit_tool import trusted_spec
from tests.t_harness.tools.harness_work.test_matrix import project

PACKAGE = Path("harness/specs/lca-report")
SLOTS = dict(
    report_json="lca_report.json",
    report_md="lca_report.md",
    calc_plan="calculation-plan.json",
    results="results.json",
    raw_dir="raw",
)


class ReportTurn:
    def __init__(self, root, monkeypatch, rev=0, *, populate=True):
        self.root = root
        self.pkg = root / PACKAGE
        self.ws = root / "workspace"
        self.folder = self.ws / "artifacts/report"
        self.folder.mkdir(parents=True)
        self.monkeypatch = monkeypatch
        self.pi = PiDriver(root, ModelProfile("offline", "test", "model"), runtime=object())
        ref = Path("harness/workflows/nodes/report-package-test.yaml")
        (root / ref).write_text(
            yaml.safe_dump(
                dict(
                    id="report-package-test",
                    agents={"executor": "executor", "reviewer": "reviewer"},
                    produces=[
                        dict(spec=str(PACKAGE), path="report/" + filename, output=slot)
                        for slot, filename in SLOTS.items()
                    ],
                )
            )
        )
        node = load_node(root, str(ref))
        self.node = at_rev(self.ws / "artifacts", node, rev) if rev else node
        self.paths = {p.output: self.ws / "artifacts" / p.path for p in self.node.produces}
        self.payload = dict(status="done", summary="ok", artifacts=[p.path for p in self.node.produces])
        self.specs = {str(PACKAGE): load_spec(root, str(PACKAGE))}
        if populate:
            source = self.pkg / "tests/valid" / ("rev1" if rev else "full")
            for file in source.iterdir():
                dest = self.folder / file.name.replace(".rev1", f".rev{rev}")
                if file.is_dir():
                    shutil.copytree(file, dest)
                else:
                    dest.write_text(file.read_text().replace("raw.rev1", f"raw.rev{rev}"))
        self.use()

    def use(self, role="executor", req=None):
        req = req or TurnRequest(self.node, role, 1, "offline", self.ws, "report", role, False)
        launch, live = self.pi.launch_spec(req)
        for k, v in launch.mcp_bindings["harness_work"]["env"].items():
            self.monkeypatch.setenv(k, v)
        self.work = Work()
        return live

    def rendered(self):
        render(self.work, "report_md")
        return self.paths["report_md"].read_bytes()

    def load(self, slot):
        return json.loads(self.paths[slot].read_bytes())

    def save(self, slot, doc):
        self.paths[slot].write_text(json.dumps(doc, ensure_ascii=False))

    def graph(self, driver):
        self.events = EventLog(self.ws)
        ctx = NodeContext(
            self.ws,
            "audit",
            driver,
            lambda *_: "offline",
            self.specs,
            self.events,
            lambda _: [],
            repo_root=self.root,
        )
        return NodeGraph(self.node, ctx)


@pytest.mark.parametrize("rev,tag", [(0, "full"), (1, "rev1")])
def test_golden_and_structured_results(project, monkeypatch, rev, tag):
    t = ReportTurn(project, monkeypatch, rev)
    golden = (t.pkg / f"tests/render_golden/{tag}.md").read_bytes()
    direct = runpy.run_path(str(t.pkg / "render/render.py"))["render_full"]
    inputs = {k: t.load(k) for k in ("report_json", "calc_plan", "results")}
    assert direct(inputs).encode() == t.rendered() == golden
    assert inputs["results"]["extension_note"]
    comparisons = inputs["results"]["comparisons"]
    assert (comparisons[0]["rel_pct"] is None) if rev else comparisons == []
    assert validate(t.work, t.payload)["findings"] == []
    assert submit(t.payload)["accepted"]
    dec = evaluate(t.work.binding, t.payload, t.work.context, mode="host", repo_root=project)
    assert dec.ok and not dec.findings


def test_timezone_locale_and_number_format(project, monkeypatch):
    t = ReportTurn(project, monkeypatch)
    code = """import json,runpy,sys
from pathlib import Path
f=runpy.run_path(sys.argv[1])
assert [f["_fmt_num"](x) for x in (None,-0.0,0.0002,1e6,1.23456)]==["N/A","0","2.000e-04","1.000e+06","1.235"]
sys.stdout.buffer.write(f["render_full"](json.loads(sys.stdin.buffer.read())).encode())"""
    data = json.dumps({k: t.load(k) for k in ("report_json", "calc_plan", "results")}).encode()
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code, str(t.pkg / "render/render.py")],
            input=data,
            capture_output=True,
            check=True,
            env={**os.environ, "TZ": tz, "LC_ALL": lang, "LANG": lang},
        ).stdout
        for tz, lang in [("UTC", "C"), ("America/New_York", "C.UTF-8")]
    ]
    assert outputs[0] == outputs[1] == (t.pkg / "tests/render_golden/full.md").read_bytes()
    assert hashlib.sha256(outputs[0]).digest() == hashlib.sha256(outputs[1]).digest()


@pytest.mark.parametrize(
    "case,expected",
    [
        ("clean", None),
        ("warn", "requirements_coverage"),
        ("markdown", "render_mismatch"),
        ("json", "render_stale"),
        ("raw", "raw_not_released"),
        ("hotspot", "hotspot_unbacked_percentage"),
    ],
)
def test_tool_reviewer_and_archived_host_agree(project, monkeypatch, case, expected):
    t = ReportTurn(project, monkeypatch)
    ok = case in ("clean", "warn")

    def mutate():
        if case == "markdown":
            with t.paths["report_md"].open("ab") as f:
                f.write(b"edited")
        elif case == "raw":
            shutil.copyfile(t.pkg / "tests/invalid/raw-not-released.json", t.paths["raw_dir"] / "a.json")
        elif case in ("json", "warn", "hotspot"):
            doc = t.load("report_json")
            if case == "json":
                doc["meta"]["product"] += "!"
            elif case == "warn":
                doc["requirements_traceability"][0]["status"] = "partial"
            else:
                doc["hotspots_and_contributions"][0]["discussion"] += "贡献 42%。"
            t.save("report_json", doc)
            if case != "json":
                t.rendered()

    class Driver:
        def run_turn(self, req):
            t.use(req=req)
            t.rendered()
            sources = {p: p.read_bytes() for p in t.folder.rglob("*") if p.is_file()}
            mutate()
            reply = validate(t.work, t.payload)
            assert reply["ok"] is ok, reply
            codes = [f["code"] for f in reply["findings"]]
            assert codes == ([expected] if expected else [])
            t.use("reviewer")
            gate = validate(t.work, subject="node_produces")
            assert gate["ok"] is ok and [f["code"] for f in gate["node_gate"]["items"]] == codes, gate
            live = t.use(req=req)
            reply = submit(t.payload)
            assert (
                reply["accepted"] is ok
                and [f["code"] for f in reply.get("warnings", reply.get("findings", []))] == codes
            )
            if not ok:
                # Accept a valid envelope, then reintroduce the same on-disk fault for the real host.
                for p, data in sources.items():
                    p.write_bytes(data)
                assert submit(t.payload)["accepted"]
                mutate()
            return TurnResult(submit_path=archive_submit(live.parent, req.attempt, {}, live=live))

    result = t.graph(Driver())._agent_fn("executor")({})
    (event,) = [e for e in t.events.read() if e["kind"] == "host_checks"]
    assert event["ok"] is ok and [f["code"] for f in event["findings"]] == ([expected] if expected else [])
    record = layout.node_dir(t.ws, t.node.run_key) / "render_record.json"
    assert record.exists() is ok
    if ok:
        assert result["next"] == "reviewer"
        body, footer = t.paths["report_md"].read_bytes().rsplit(b"<!-- harness-render ", 1)
        trailer = json.loads(footer.removesuffix(b" -->\n"))
        audit = json.loads(record.read_bytes())
        assert audit == {**trailer, "slot": "report_md", "path": str(t.paths["report_md"])}
        assert audit["body_sha256"] == hashlib.sha256(body).hexdigest()
        assert any(e["kind"] == "render" and e.get("inputs") == audit["inputs"] for e in t.events.read())
    assert not list((t.ws / "artifacts").rglob("*.render.json"))


def test_locked_script_refused_at_all_stages(project, monkeypatch):
    t = ReportTurn(project, monkeypatch)
    t.rendered()
    script = t.pkg / "render/render.py"
    original = script.read_bytes()
    script.write_bytes(original + b"\n")
    for fn in [
        lambda: load_spec(project, str(PACKAGE)),
        lambda: load_spec_package(project, t.pkg),
        lambda: trusted_spec(project, "lca-report"),
    ]:
        with pytest.raises(ConfigError, match="sha256 mismatch"):
            fn()
    with pytest.raises(ValueError, match="renderer hash mismatch"):
        render(t.work, "report_md")
    assert not submit(t.payload)["accepted"]
    assert not evaluate(t.work.binding, t.payload, t.work.context, mode="host", repo_root=project).ok

    script.write_bytes(original)

    class Driver:
        def run_turn(self, req):
            live = t.use(req=req)
            assert submit(t.payload)["accepted"]
            archived = archive_submit(live.parent, req.attempt, {}, live=live)
            script.write_bytes(original + b"\n")
            return TurnResult(submit_path=archived)

    failed = t.graph(Driver())._agent_fn("executor")({})
    assert failed["outcome"]["kind"] == "failed"
    assert "sha256 mismatch" in failed["outcome"]["reason"]
    assert not list(t.ws.rglob("render_record.json"))


def test_revision_two_raw_and_required_sections(project, monkeypatch):
    t = ReportTurn(project, monkeypatch, 2)
    (t.folder / "raw").mkdir()
    (t.folder / "raw/a.json").write_text("damaged original")
    doc = t.load("report_json")
    revision = doc.pop("revision")
    t.save("report_json", doc)
    t.rendered()
    assert [f["code"] for f in validate(t.work, t.payload)["findings"]] == ["revision_missing"]
    doc["revision"] = revision
    t.save("report_json", doc)
    t.rendered()
    for path in (t.folder / "raw/a.json", t.folder / "lca_report.rev1.md"):
        with pytest.raises(PermissionError):
            t.work.guard.write_target(path)
    assert submit(t.payload)["accepted"]


def test_five_slot_digest_and_approve_target(project, monkeypatch):
    t = ReportTurn(project, monkeypatch)
    t.rendered()
    initial = outputs_digest(t.ws, t.node, t.specs)
    t.use("reviewer")
    for path in t.paths.values():
        if path.is_dir():
            path = path / "a.json"
        data = path.read_bytes()
        path.write_bytes(data + b" ")
        assert outputs_digest(t.ws, t.node, t.specs) != initial
        assert not validate(t.work, {"verdict": "approve"})["ok"]
        path.write_bytes(data)
    assert outputs_digest(t.ws, t.node, t.specs) == initial
    assert validate(t.work, {"verdict": "approve"})["ok"]


def test_blocked_without_artifacts(project, monkeypatch):
    t = ReportTurn(project, monkeypatch, populate=False)
    payload = {"status": "blocked", "reason": "无法取得必要的计算输入，缺少可复核的原始计算结果。"}

    class Driver:
        def run_turn(self, req):
            live = t.use(req=req)
            assert validate(t.work, payload)["ok"]
            assert submit(payload)["accepted"]
            return TurnResult(submit_path=archive_submit(live.parent, req.attempt, {}, live=live))

    t.graph(Driver())._agent_fn("executor")({})
    assert any(e["kind"] == "submit" and e["outcome"] == "blocked" for e in t.events.read())
    assert not list(t.folder.iterdir())


def test_structured_references_provenance_and_raw_math(project, monkeypatch):
    t = ReportTurn(project, monkeypatch, 1)
    report = t.load("report_json")
    report["sections"][0]["text"] = "## 越权标题"
    report["provenance"][0].update(target="/absent", evidence=["unregistered"])
    report["results_commentary"][0]["category"] = "undeclared"
    report["comparisons_discussion"][0]["comparison_id"] = "absent"
    report["hotspots_and_contributions"][0]["provenance"] = "tool_backed"
    report["revision"]["prior_diff"][0]["current_raw"] = "report/raw/b.json"
    for rev, ident in [(0, "B1"), (1, "B2")]:
        folder = t.ws / "artifacts/bom"
        folder.mkdir(exist_ok=True)
        name = "bom.rev1.json" if rev else "bom.json"
        (folder / name).write_text(json.dumps({"items": [{"item_id": ident}]}))
    t.save("report_json", report)
    results = t.load("results")
    results["results"][1]["amount"] = 123
    results["results"][1]["impacts"]["气候"]["value"] = 567
    t.save("results", results)
    t.rendered()
    findings = validate(t.work, t.payload)["findings"]
    assert {f["code"] for f in findings} == {
        "amount_mismatch",
        "comparison_math_mismatch",
        "impact_value_mismatch",
        "dangling_item_ref",
        "dangling_result_ref",
        "dangling_comparison_ref",
        "dangling_evidence_ref",
        "section_structure_violation",
        "provenance_pointer_invalid",
        "tool_backed_without_tool_evidence",
        "hotspot_wrong_provenance",
        "revision_incomplete",
    }
