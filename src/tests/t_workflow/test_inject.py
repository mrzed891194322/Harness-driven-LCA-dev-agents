
from backend.workflow.config import load_node, load_spec, load_workflow
from backend.workflow.inject import (
    Injector,
    injection_event_payload,
    schema_summary,
    write_session_injection_doc,
)
from tests.t_workflow.conftest import REPO, make_node, node_ref, spec_ref


def _node(root):
    make_node(root, "summarize", requires=["text"], produces=[{"spec": spec_ref("summary"), "path": "summary/s.md"}])
    return load_node(root, node_ref("summarize"))


def test_system_order(wf_root):
    node = _node(wf_root)
    s = Injector(wf_root).system(node, "executor")
    assert s.index("# 红线") < s.index("# 语言") < s.index("# 知识库") < s.index("# 角色：执行者") < s.index("# 工具与技能")
    assert "AGENTS.md" not in s and "access" not in s


def test_user_sections_and_rework(wf_root):
    node = _node(wf_root)
    ws = wf_root / "workspace/artifacts"
    (ws / "plan").mkdir(parents=True)
    (ws / "plan/main_plan.md").write_text("# 计划X", encoding="utf-8")
    (ws / "text").mkdir()
    (ws / "text/p.md").write_text("段落", encoding="utf-8")
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    inj = Injector(wf_root)
    first = inj(node, "executor", 1, None, specs)
    assert first.index("<plan>") < first.index("<inputs>") < first.index("<deliverable_summary>")
    assert "计划X" in first and "段落" not in first  # inputs are paths only
    assert "<rework>" not in first
    second = inj(node, "executor", 2, "- 改A", specs)
    assert second.rstrip().endswith("</rework>") and "只改下面这些问题" in second


def test_schema_summary():
    s = schema_summary({"type": "object", "required": ["items"], "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}}}}}})
    assert "items（必填）" in s and "name" in s

def test_reviewer_notes_path_is_file_under_agent_dir(wf_root):
    node = _node(wf_root)
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    text = Injector(wf_root)(node, "reviewer", 1, None, specs)
    assert "reviewer/notes.md" in text
    assert "禁止用 write 覆盖成文件" in text


def test_reviewer_re_review_section(wf_root):
    """attempt>1 reviewer gets <re_review> must-submit; prior issues optional; no <rework>."""
    node = _node(wf_root)
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    inj = Injector(wf_root)
    first = inj(node, "reviewer", 1, None, specs)
    assert "<re_review>" not in first
    second = inj(node, "reviewer", 2, "- 位置：claims[0]；问题：单位缩短", specs)
    assert "<re_review>" in second
    assert "必须再次调用 mcp__lca_harness__submit" in second
    assert "上轮已接受的 verdict 不算本回合交付" in second
    assert "上轮 reject 要点" in second and "单位缩短" in second
    assert "<rework>" not in second



def test_session_injection_doc(wf_root):
    node = _node(wf_root)
    (wf_root / "workspace/artifacts/plan").mkdir(parents=True)
    (wf_root / "workspace/artifacts/plan/main_plan.md").write_text("# P", encoding="utf-8")
    (wf_root / "workspace/artifacts/text").mkdir(parents=True)
    (wf_root / "workspace/artifacts/text/p.md").write_text("x", encoding="utf-8")
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    inj = Injector(wf_root)
    user = inj(node, "executor", 1, None, specs)
    report = inj.build_session_injection_report(
        node, "executor", attempt=1, user_prompt=user, run_id="ut-session-inj"
    )
    ws = wf_root / "workspace"
    dest = write_session_injection_doc(wf_root, report, workspace=ws)
    assert (dest / "injection.md").is_file() and (dest / "injection.json").is_file()
    # primary = workspace/_run/sessions
    assert "runs/_run/sessions" in dest.as_posix().replace("\\", "/")
    local = wf_root / ".local/runs/ut-session-inj/sessions/summarize.executor.1"
    audit = ws / "audit/runs/ut-session-inj/sessions/summarize.executor.1"
    assert (local / "injection.md").is_file()
    assert (audit / "injection.json").is_file()
    md = (dest / "injection.md").read_text(encoding="utf-8")
    assert "顶层提示词" in md and "普通提示词" in md
    payload = injection_event_payload(report, session_doc="x")
    assert payload["schema"] == "harness.injection.session/2"
    assert "system_prompt" in payload["sections"]
    assert report["ok"] is True


def test_bom_extract_01_submit_tool_and_deliverable_path():
    _, nodes = load_workflow(REPO, "bom-extract-01")
    node = nodes[0]
    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    inj = Injector(REPO)
    sys = inj.system(node, "executor")
    assert "mcp__lca_harness__submit" in sys
    assert "完成时调用 mcp__lca_harness__submit" in sys
    assert "workspace/artifacts/<类型>" not in sys
    assert "runs/_run/artifacts" in sys
    assert "runs/_run/notes" in sys
    user = inj(node, "executor", 1, None, specs)
    assert "runs/_run/artifacts/bom/claims.json" in user
    assert "runs/_run/notes/bom-extract-01/executor" in user
    assert "runs/_run/feedback/bom-extract-01" in user
    assert "runs/bom-extract-01/feedback" not in user
    assert "runs/bom-extract-01/executor" not in user
    report = inj.build_session_injection_report(node, "executor", attempt=1, user_prompt=user, run_id="dry")
    ft = report["sections"]["tools"]["file_tools"]
    assert "mcp__lca_harness__submit" in ft


def test_bom_extract_01_reviewer_notes_under_run():
    _, nodes = load_workflow(REPO, "bom-extract-04")
    node = nodes[0]
    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces}
    text = Injector(REPO)(node, "reviewer", 1, None, specs)
    assert "runs/_run/notes/bom-extract-04/reviewer/notes.md" in text
    assert "runs/bom-extract-04/reviewer" not in text


def _trio_node(root):
    make_node(
        root,
        "orch",
        requires=["text"],
        produces=[{"spec": spec_ref("summary"), "path": "summary/s.md"}],
        agents={
            "orchestrator": "orchestrator",
            "executor": "executor",
            "reviewer": "reviewer",
        },
    )
    return load_node(root, node_ref("orch"))


def _orch_user(wf_root, attempt, *, last=None, rework=None, outputs_digest=None):
    node = _trio_node(wf_root)
    ws = wf_root / "workspace/artifacts"
    (ws / "plan").mkdir(parents=True, exist_ok=True)
    (ws / "plan/main_plan.md").write_text("# 计划X", encoding="utf-8")
    (ws / "text").mkdir(exist_ok=True)
    (ws / "text/p.md").write_text("段落", encoding="utf-8")
    specs = {spec_ref("summary"): load_spec(wf_root, spec_ref("summary"))}
    context = {}
    if last is not None:
        context["last"] = last
    if outputs_digest is not None:
        context["outputs_digest"] = outputs_digest
    return Injector(wf_root)(node, "orchestrator", attempt, rework, specs, context or None)


def test_orchestrator_first_turn_has_no_route_state(wf_root):
    text = _orch_user(wf_root, 1)
    assert "<route_state>" not in text


def test_orchestrator_route_state_after_executor_done(wf_root):
    artifacts = ["workspace/runs/_run/artifacts/bom/claims.json"]
    text = _orch_user(
        wf_root,
        2,
        last={
            "executor": {
                "status": "done",
                "artifacts": artifacts,
                "submitted_at": "2026-12-01T10:40:00+0800",
                "outputs_digest": "digest-exec-done",
                "summary": "已写完 claims 正文，不应注入",
                "issues": [{"where": "claims[0]", "problem": "不应出现在 route_state"}],
            }
        },
    )
    assert "<route_state>" in text
    start = text.index("<route_state>")
    end = text.index("</route_state>") + len("</route_state>")
    block = text[start:end]
    assert '"agent": "executor"' in block
    assert '"status": "done"' in block
    assert artifacts[0] in block
    assert "2026-12-01T10:40:00+0800" in block
    assert "digest-exec-done" in block
    assert "claims 正文" not in block
    assert "不应出现在 route_state" not in block
    assert "claims[0]" not in block


def test_orchestrator_route_state_after_reviewer_reject_keeps_rework(wf_root):
    rework = "- 位置：claims[0]；问题：单位缩短"
    text = _orch_user(
        wf_root,
        3,
        rework=rework,
        last={
            "executor": {"status": "done", "artifacts": ["summary/s.md"]},
            "reviewer": {
                "verdict": "reject",
                "submitted_at": "2026-12-01T10:50:00+0800",
                "outputs_digest": "digest-rev-reject",
                "issues": [{"where": "claims[0]", "problem": "单位缩短", "expected": "完整单位"}],
            },
        },
    )
    assert "<route_state>" in text
    start = text.index("<route_state>")
    end = text.index("</route_state>") + len("</route_state>")
    block = text[start:end]
    assert '"agent": "reviewer"' in block
    assert '"verdict": "reject"' in block
    assert "2026-12-01T10:50:00+0800" in block
    assert "digest-rev-reject" in block
    assert "单位缩短" not in block
    assert "<rework>" in text
    assert "只改下面这些问题" in text
    assert rework in text


def test_orchestrator_route_state_after_reviewer_approve(wf_root):
    text = _orch_user(
        wf_root,
        3,
        last={
            "executor": {"status": "done", "artifacts": ["summary/s.md"]},
            "reviewer": {
                "verdict": "approve",
                "submitted_at": "2026-12-01T11:00:00+0800",
                "outputs_digest": "digest-rev-approve",
            },
        },
    )
    assert "<route_state>" in text
    start = text.index("<route_state>")
    end = text.index("</route_state>") + len("</route_state>")
    block = text[start:end]
    assert '"agent": "reviewer"' in block
    assert '"verdict": "approve"' in block
    assert "2026-12-01T11:00:00+0800" in block
    assert "digest-rev-approve" in block
    assert "<rework>" not in text
