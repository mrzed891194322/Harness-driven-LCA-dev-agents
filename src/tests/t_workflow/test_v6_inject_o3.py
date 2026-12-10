"""harness-arch-v6 §4.3 injection sections and D22 O3 (ProductCheckContext workspace/repo_root/knowledge, CLI)."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from backend.workflow.config import load_node
from backend.workflow.inject import Injector
from harness.tools.shared.spec_runtime.package import load_product_package
from harness.tools.shared.spec_runtime.product import check_product
from tests.t_workflow.conftest import REPO, make_spec, make_workflow

CTX_CHECK = '''import json
from spec_runtime.api import Finding


def check(ctx):
    seen = {"workspace": str(ctx.workspace), "repo_root": str(ctx.repo_root), "knowledge": str(ctx.knowledge),
            "rev": ctx.rev, "inputs": {k: (str(v.root) if v else None) for k, v in ctx.inputs.items()}}
    return [Finding("ctx", "warn", json.dumps(seen))]
'''


def _ctx_spec(root):
    pkg = make_spec(root, "t-ctx", inputs={"src_md": {"spec": "t-note", "slot": "note_md", "optional": True}},
                    checks=[{"entry": "checks/ctx.py:check", "severity": "warn"}])
    (pkg / "checks/ctx.py").write_text(CTX_CHECK, encoding="utf-8")
    return pkg


def _seen(gate):
    return json.loads(next(f.msg for f in gate.items if f.code == "ctx"))


def test_product_check_context_locates_workspace_repo_and_knowledge(wf_root):
    pkg = _ctx_spec(wf_root)
    spec = load_product_package(wf_root, pkg)
    ws = wf_root / "workspace"
    out = ws / "artifacts/x/note.rev2.md"
    out.parent.mkdir(parents=True)
    out.write_text("ok\n", encoding="utf-8")
    inp = ws / "input/plan/p.rev1.md"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text("plan\n", encoding="utf-8")
    gate = check_product(wf_root, spec, outputs={"note_md": out}, inputs={"src_md": inp},
                         workspace=ws, repo_root=wf_root)
    seen = _seen(gate)
    assert seen["workspace"] == str(ws) and seen["repo_root"] == str(wf_root)
    assert seen["knowledge"] == str(ws / "input/knowledge")
    assert seen["rev"] == 2 and seen["inputs"]["src_md"] == str(inp)  # refs read the resolved rev path


def test_spec_cli_workspace_and_repo_root_flags(wf_root):
    _ctx_spec(wf_root)
    ws = wf_root / "workspace"
    out = ws / "artifacts/x/note.md"
    out.parent.mkdir(parents=True)
    out.write_text("ok\n", encoding="utf-8")
    cli = REPO / "harness/tools/shared/spec_runtime/cli.py"
    # file-path entry and ``-m`` module entry, each with explicit and inferred workspace
    entries = {
        "file": [sys.executable, str(cli)],
        "module": [sys.executable, "-m", "harness.tools.shared.spec_runtime.cli"],
    }
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}  # clean env: no inherited PYTHONPATH
    for how, entry in entries.items():
        for extra in (["--workspace", str(ws)], []):  # explicit, then inferred from the artifacts/ ancestor
            res = subprocess.run(entry + ["check", "t-ctx", "--slot", f"note_md={out}", "--repo-root", str(wf_root)] + extra,
                                 capture_output=True, text=True, cwd=REPO, env=env)
            assert res.returncode == 0, res.stdout + res.stderr
            f = next(x for x in json.loads(res.stdout)["findings"] if x["code"] == "ctx")
            seen = json.loads(f["msg"])
            assert seen["workspace"] == str(ws) and seen["knowledge"] == str(ws / "input/knowledge"), how


def test_user_message_sections_per_role(wf_root):
    make_workflow(wf_root, "t-wf", {"a": {}, "b": {"slots": {"note_md": "b/n.md"}, "requires": ["a"],
                                              "redo": {"may_redo": ["a"]}}})
    node = load_node(wf_root, "t-wf", "b")
    (wf_root / "workspace/input/plan").mkdir(parents=True, exist_ok=True)
    (wf_root / "workspace/input/plan/main_plan.yaml").write_text("计划正文\n", encoding="utf-8")
    (wf_root / ".local/plan/main_plan.yaml").write_text("计划正文\n", encoding="utf-8")
    inj = Injector(wf_root, wf_root / "workspace")
    msg = {"from": "orchestrator", "to": "writer", "intent": "dispatch", "body": "请写", "files": [], "seq": 1}
    orch = inj(node, "orchestrator", 1, None, {}, {"redo_targets": {"a": ["a/note.md"]}, "inputs": {}})
    writer = inj(node, "writer", 1, None, {}, {"message": msg, "inputs": {}})
    assert "a/note.md" in orch and "回溯" in orch
    for p in (orch, writer):
        assert "<plan>" in p and "<deliverable_t-note>" in p and "<redo_policy>" in p
        assert "<route_state>" not in p
    assert "<message" in writer and "请写" in writer and "<message" not in orch
    assert "<check_failure>" not in orch
    with_fail = inj(node, "orchestrator", 2, None, {}, {"check_failure": "- [note_bad] BAD", "inputs": {}})
    assert "<check_failure>" in with_fail


def test_system_prompt_role_prompts_and_product_spec(wf_root):
    make_workflow(wf_root, "t-wf", ["a"])
    node = load_node(wf_root, "t-wf", "a")
    inj = Injector(wf_root, wf_root / "workspace")
    msg_dir = wf_root / "harness/specs/message/prompts"
    orch_md = (msg_dir / "orchestrator.md").read_text(encoding="utf-8").strip().splitlines()[0]
    rev_md = (msg_dir / "reviewer.md").read_text(encoding="utf-8").strip().splitlines()[0]
    systems = {a: inj.system(node, a) for a in node.all_agents}
    assert orch_md in systems["orchestrator"] and orch_md not in systems["writer"]
    assert rev_md in systems["reviewer"] and rev_md not in systems["writer"]
    for s in systems.values():
        assert "<spec id=t-note" in s and "kind=product" in s and "kind=message" in s
