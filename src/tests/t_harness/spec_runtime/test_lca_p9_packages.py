"""Synthetic package fixtures, real work-server submissions and host rechecks."""
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.workflow.config import load_node, load_spec
from backend.workflow.events import EventLog
from backend.workflow.node_graph import NodeContext, NodeGraph
from backend.workflow.pi_driver import PiDriver
from backend.workflow.revisions import at_rev
from backend.workflow.submit_archive import archive_submit
from backend.workflow.turn import TurnRequest, TurnResult
from harness.tools.mcp.harness_work.main import submit
from harness.tools.shared.spec_runtime import receipt_checks
from harness.tools.shared.spec_runtime.submit_tool import document_to_binding, trusted_spec
from tests.t_harness.tools.harness_work.test_matrix import project

WARNINGS = {
    "bom": {"bom_extracted_incomplete", "bom_ledger_count_mismatch", "bom_gap_or_disposal_unnoted"},
    "mapping": {"emission_direction_suspect", "disposal_candidates_unassessed",
                "process_exchange_count_mismatch", "provider_pair_count_mismatch"},
}


def _prepare(project, kind, case="valid", rev=0):
    node_id = f"lca-{kind}" + ("-revise" if rev else "")
    node = load_node(project, f"harness/workflows/nodes/{node_id}.yaml")
    ws = project / "workspace"
    folder = ws / "artifacts" / kind
    fixture = project / "harness/specs" / f"lca-{kind}" / "tests" / case
    folder.mkdir(parents=True)
    for file in fixture.iterdir():
        if file.name in ("bad_schema.json", "malformed.json"):
            continue
        suffix = f".rev{rev}" if rev else ""
        target = folder / (file.stem + suffix + file.suffix)
        if file.is_dir():
            shutil.copytree(file, target)
        else:
            shutil.copyfile(file, target)
    if rev:
        node = at_rev(ws / "artifacts", node, rev)
    return node, folder, fixture


def _launch(project, req, monkeypatch):
    driver = PiDriver(project, ModelProfile("offline", "test", "m"), runtime=object())
    spec, live = driver.launch_spec(req)
    for key, value in spec.mcp_bindings["harness_work"]["env"].items():
        monkeypatch.setenv(key, value)
    return live


def _payload(node):
    return {"status": "done", "summary": "ok", "artifacts": [p.path for p in node.produces]}


def _submit_once(project, node, monkeypatch, payload=None):
    req = TurnRequest(node, "executor", 1, "offline", project / "workspace", "test", "p9", False)
    _launch(project, req, monkeypatch)
    return submit(payload or _payload(node))


@pytest.mark.parametrize("kind", ["bom", "mapping"])
def test_valid_package(project, kind, monkeypatch):
    node, _, _ = _prepare(project, kind)
    result = _submit_once(project, node, monkeypatch)
    assert result["accepted"] and result["warnings"] == []


@pytest.mark.parametrize("kind", ["bom", "mapping"])
def test_warning_submit_and_host_each_check_once(project, kind, monkeypatch):
    node, _, _ = _prepare(project, kind, "invalid")
    ws = project / "workspace"
    specs = {p.spec: load_spec(project, p.spec) for p in node.produces}
    checks = node.spec_binding(project, "executor").checks
    calls = Counter()
    load = receipt_checks._load_check

    def traced(folder, entry):
        fn = load(folder, entry)

        def check(ctx):
            calls[ctx.mode, entry] += 1
            return fn(ctx)
        return check
    monkeypatch.setattr(receipt_checks, "_load_check", traced)
    tool_warnings = []

    class Driver:
        def run_turn(self, req):
            live = _launch(project, req, monkeypatch)
            reply = submit(_payload(node))
            assert reply["accepted"], reply
            tool_warnings.extend(reply["warnings"])
            assert {x["code"] for x in tool_warnings} == WARNINGS[kind]
            assert all(x["severity"] == "warn" for x in tool_warnings)
            return TurnResult(submit_path=archive_submit(live.parent, req.attempt, {}, live=live))

    events = EventLog(ws)
    ctx = NodeContext(ws, "offline", Driver(), lambda *_: "fixture", specs, events, lambda _: [], repo_root=project)
    result = NodeGraph(node, ctx)._agent_fn("executor")({})
    assert result["next"] == "reviewer", result
    for event_kind in ("submit", "host_checks"):
        event, = [row for row in events.read() if row["kind"] == event_kind]
        assert event["findings"] == tool_warnings
    assert calls == Counter((mode, c["entry"]) for c in checks if "done" in c["on"] for mode in ("tool", "host"))


@pytest.mark.parametrize("fault,code", [("schema", "schema_validation"), ("artifacts", "artifacts_incomplete")])
def test_bom_rejects_invalid_delivery(project, monkeypatch, fault, code):
    node, folder, fixture = _prepare(project, "bom")
    payload = _payload(node)
    if fault == "schema":
        shutil.copyfile(fixture.parent / "invalid/bad_schema.json", folder / "bom.json")
    else:
        payload["artifacts"].remove("bom/bom.md")
    result = _submit_once(project, node, monkeypatch, payload)
    assert not result["accepted"] and code in {f["code"] for f in result["findings"]}


@pytest.mark.parametrize("fault,code", [("missing", "lci_dir_missing"), ("empty", "lci_dir_empty"),
                                         ("invalid", "lci_json_invalid"), ("valid", None)])
def test_revision_checks_only_current_lci(project, monkeypatch, fault, code):
    node, folder, fixture = _prepare(project, "mapping", rev=2)
    folder.joinpath("LCI.rev2").rename(folder / "LCI")
    if fault == "valid":
        shutil.copytree(folder / "LCI", folder / "LCI.rev2")
        (folder / "LCI/processes/p1.json").write_text("bad")
    elif fault != "missing":
        (folder / "LCI.rev2").mkdir()
        if fault == "invalid":
            shutil.copyfile(fixture.parent / "invalid/malformed.json", folder / "LCI.rev2/p.json")
    result = _submit_once(project, node, monkeypatch)
    assert result["accepted"] is (code is None), result
    if code:
        assert any(f["code"] == code and f["severity"] == "block" for f in result["findings"])


def test_explicit_rollback_ref_and_bound_identity(project):
    from harness.tools.shared.spec_runtime.binding import compile_binding

    for name in ("lca-bom", "lca-mapping", "summary.yaml"):
        spec = trusted_spec(project, name)
        assert spec.format == ("legacy" if name == "summary.yaml" else "package")
        doc = compile_binding(spec, ["done", "blocked", "redo_upstream"], root=project).to_dict()
        doc["spec"]["path"] = "/untrusted"
        assert document_to_binding(project, doc).spec.path == f"harness/specs/{name}"
        if spec.format == "package":
            with pytest.raises(ValueError):
                trusted_spec(project, f"{name}.yaml")


def test_three_way_merge_changes_disjoint_node_keys(project, tmp_path):
    for kind, title, revise_title in [("bom", "前景清单（BOM）", "清单修订"), ("mapping", "背景映射与 LCI", "映射修订")]:
        for revise in (False, True):
            name = f"lca-{kind}" + ("-revise" if revise else "")
            ours = project / f"harness/workflows/nodes/{name}.yaml"
            rules = ["delivery/status", "delivery/provenance", "lca/method"]
            rules += ["lca/knowledge-files", "lca/inventory"] if kind == "bom" else ["lca/inventory", "lca/mapping", "lca/openlca"]
            if revise:
                rules += ["lca/revise", f"lca/revise-{kind}"]
            requires = {
                ("bom", False): "", ("bom", True): "plan/main_plan.md, plan/revise_plan.md, bom/bom.json",
                ("mapping", False): "bom/bom.json",
                ("mapping", True): "plan/revise_plan.md, bom/bom.json, mapping/mapping.json, mapping/LCI",
            }[kind, revise]
            text = f"id: {name}\ntitle: {revise_title if revise else title}\n"
            if requires:
                text += f"requires: [{requires}]\n"
            text += f"produces:\n  - {{spec: harness/specs/lca-{kind}.yaml, path: {kind}/{kind}.json}}\n"
            text += "inject: [" + ", ".join(f"rules/{r}.yaml" for r in rules) + "]\nagents:\n"
            for role in ("executor", "reviewer"):
                value = role
                if kind == "mapping":
                    budget = "" if revise else ", max_turns: 120"
                    value = f"{{agent: {role}{budget}, tools: {{mcp: [control_openlca]}}}}"
                text += f"  {role}: {value}\n"
            base, theirs = tmp_path / "base.yaml", tmp_path / "theirs.yaml"
            base.write_text(text)
            theirs.write_text(text.replace("agents:\n", "agents:\n  orchestrator: orchestrator\n"))
            old, new = yaml.safe_load(text), yaml.safe_load(ours.read_text())
            expected = {"produces", "inject", "requires"} if revise else {"produces", "inject"}
            assert {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)} == expected
            merged = subprocess.run(["git", "merge-file", "-p", ours, base, theirs], capture_output=True, text=True, check=True)
            assert yaml.safe_load(merged.stdout) == {**new, "agents": yaml.safe_load(theirs.read_text())["agents"]}
