"""First acceptance locks one real, host-bound work round."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.workflow.config import load_node
from backend.workflow.submit_archive import archive_submit
from harness.tools.mcp.harness_work.main import submit
from harness.tools.shared.spec_runtime.submit_evaluate import _norm
from harness.tools.shared.spec_runtime.submit_tool import accepted_record
from tests.t_harness.tools.harness_work.test_matrix import TRIO, launch, project


def bind_round(project, agent, monkeypatch):
    launch_spec, live = launch(project, load_node(project, TRIO), agent)
    env = launch_spec.mcp_bindings["harness_work"]["env"]
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return live, Path(env["WORKFLOW_WORK_CONTEXT"]), Path(env["WORKFLOW_SPEC_BINDING_FILE"])


def test_first_accept_wins_with_concurrent_alternating_payloads(project, monkeypatch):
    live, context, binding = bind_round(project, "orchestrator", monkeypatch)
    record = accepted_record(binding, 1)
    original = {p: set(p.iterdir()) for p in (live.parent, record.parent)}
    payloads = [{"status": "assign_executor" if i % 2 else "assign_reviewer", "summary": str(i)} for i in range(40)]
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(submit, payloads))
    winner, = [i for i, result in enumerate(results) if result["accepted"]]
    assert all(result.get("already_submitted") for i, result in enumerate(results) if i != winner)
    assert json.loads(live.read_bytes())["summary"] == payloads[winner]["summary"]
    assert live.read_bytes() == record.read_bytes()
    for folder, before in original.items():
        assert set(folder.iterdir()) - before == {p for p in (record, live) if p.parent == folder}
    archive_submit(live.parent, 1, {}, live=live)
    work = json.loads(context.read_text())
    work["round"] = 2
    context.write_text(json.dumps(work))
    assert submit({"status": "assign_executor", "summary": "next host turn"})["accepted"]
    assert live.read_bytes() == accepted_record(binding, 2).read_bytes()


def test_reviewer_reject_is_an_accepted_handoff(project, monkeypatch):
    live, _, binding = bind_round(project, "reviewer", monkeypatch)
    payload = {"verdict": "reject", "issues": [{"where": "claim", "problem": "missing", "expected": "evidence"}]}
    assert submit(payload)["accepted"]
    second = submit({"verdict": "approve"})
    assert not second["accepted"] and second["already_submitted"]
    assert json.loads(live.read_bytes())["verdict"] == "reject"
    assert live.read_bytes() == accepted_record(binding, 1).read_bytes()


def test_norm_strips_artifact_prefixes():
    for p in ("bom/claims.json", "workspace/artifacts/bom/claims.json", "artifacts/bom/claims.json",
              "workspace/runs/_run/artifacts/bom/claims.json", "runs/_run/artifacts/bom/claims.json",
              "./bom/claims.json", "./workspace/artifacts/bom/claims.json", "/bom/claims.json/"):
        assert _norm(p, "") == "bom/claims.json"
    assert _norm("/r/out/bom/claims.json", "/r/out") == "bom/claims.json"
