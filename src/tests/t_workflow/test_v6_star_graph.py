"""harness-arch-v6 §5 / §6: star NodeGraph — routing, deliver exits, product gate retries, budgets, node_status."""
from __future__ import annotations

import json

import pytest

from backend.workflow import agent_models
from backend.workflow.config import load_workflow
from backend.workflow.inject import Injector
from backend.workflow.runner import Runner
from tests.t_workflow.fake_driver import BLOCK, FakeDriver

PLAN = {"main_plan.yaml": "# 计划\n写一段。\n"}


def _run(root, script=None, wid="t-wf", **kw):
    wf, nodes = load_workflow(root, wid)
    d = FakeDriver(root, script, **kw)
    out = Runner(root, wf, nodes, d, workspace=root / "workspace",
                 prompt_builder=Injector(root, root / "workspace")).run(plans={wf.plan_file: PLAN["main_plan.yaml"]})
    return out, d


def _status(root, path="t-wf/a"):
    return json.loads((root / f"workspace/runs/{path}/status.json").read_text(encoding="utf-8"))


def _events(root, kind=None):
    rows = [json.loads(x) for x in (root / "workspace/runs/_run/events.jsonl").read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if kind is None or r["kind"] == kind]


def _messages(root, path="t-wf/a"):
    d = root / f"workspace/runs/{path}/messages"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))]


def _ctx(req):
    return json.loads(open(req.extra["control_context_path"], encoding="utf-8").read())


def test_happy_path_routes_through_the_orchestrator(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", ["a"])
    out, d = _run(wf_root)
    assert out == "completed"
    assert [c[1] for c in d.calls] == ["orchestrator", "writer", "orchestrator", "reviewer", "orchestrator"]
    msgs = _messages(wf_root)
    assert [(m["from"], m["to"], m["intent"]) for m in msgs] == [
        ("orchestrator", "writer", "dispatch"), ("writer", "orchestrator", "report"),
        ("orchestrator", "reviewer", "dispatch"), ("reviewer", "orchestrator", "review")]
    assert msgs[-1]["verdict"]["decision"] == "allow_submit" and msgs[-1]["reviewed_digest"]
    assert _status(wf_root)["status"] == "passed"
    assert (wf_root / "workspace/runs/t-wf/a/orchestrator/attempt_3/submit.json").is_file()
    assert (wf_root / "workspace/runs/t-wf/a/writer/attempt_1/submit.json").is_file()


def test_sub_agent_cannot_send_to_another_sub_agent(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", ["a"])
    bad = {"to": "reviewer", "intent": "report", "for_spec": "t-note", "body": "直接给审核"}
    out, d = _run(wf_root, {("a", "writer"): [bad]})
    assert out == "failed"
    replies = [r for k, a, rs in d.replies if a == "writer" for r in rs]
    assert replies and not replies[0]["accepted"]
    assert "orchestrator" in json.dumps(replies[0]["errors"], ensure_ascii=False)


@pytest.mark.parametrize("exit_,status", [("blocked", "blocked"), ("failed", "failed")])
def test_deliver_terminal_exits(wf_root, exit_, status):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", ["a"])
    out, _ = _run(wf_root, {("a", "orchestrator"): [exit_]})
    assert out == "failed" and _status(wf_root)["status"] == status  # a blocked node ends the run as failed


def test_sub_agent_blocked_is_relayed_by_orchestrator(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", ["a"])
    out, d = _run(wf_root, {("a", "writer"): ["blocked"]})
    assert out == "failed" and _status(wf_root)["status"] == "blocked"
    assert BLOCK in _status(wf_root)["error"]
    assert _messages(wf_root)[-1]["intent"] == "blocked"


def test_redo_upstream_requeues_segment_and_respects_max_redos(wf_root):
    from tests.t_workflow.conftest import make_workflow

    nodes = {"a": {}, "b": {"slots": {"note_md": "b/note.md"}},
             "c": {"slots": {"note_md": "c/note.md"}, "redo": {"may_redo": ["b"]}}}
    make_workflow(wf_root, "t-wf", nodes, max_redos=1)
    out, d = _run(wf_root, {("c", "orchestrator"): [("redo", "b")]})
    assert out == "completed"
    order = [c[0] for c in d.calls if c[1] == "orchestrator"]
    first_c = order.index("c")
    assert "b@rev1" in order[first_c:] and order[-1].startswith("c")
    assert _status(wf_root, "t-wf/c")["status"] == "redo_upstream"
    redo_prompts = [p for (n, a, _), p in zip(d.calls, d.prompts) if n == "b@rev1"]
    assert redo_prompts and all("<redo_policy>" in p or "<redo" in p for p in redo_prompts)
    # with max_redos=0 the control server rejects the redo request; the orchestrator cannot settle
    make_workflow(wf_root, "t-wf", nodes, max_redos=0)
    out, d = _run(wf_root, {("c", "orchestrator"): [("redo", "b")]})
    assert out == "failed"
    errs = [r for _, a, rs in d.replies if a == "orchestrator" for r in rs if not r["accepted"]]
    assert errs


def test_check_failure_returns_to_orchestrator_and_retries(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", ["a"])
    out, d = _run(wf_root, {("a", "writer"): [("write", "BAD\n")]})
    assert out == "completed"
    assert len(_events(wf_root, "check_failed")) == 1
    orch_prompts = [p for (n, a, _), p in zip(d.calls, d.prompts) if a == "orchestrator"]
    assert any("<check_failure>" in p for p in orch_prompts)
    assert list((wf_root / "workspace/runs/t-wf/a/messages/check_failures").glob("*"))


def test_check_retries_exhausted(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", {"a": {"budget": {"max_check_retries": 0}}})
    out, _ = _run(wf_root, {("a", "writer"): [("write", "BAD\n")]})
    assert out == "failed"
    st = _status(wf_root)
    assert st["reason"] == "budget_exhausted" and "check_retries_exhausted" in st["error"]


@pytest.mark.parametrize("budget,script,which", [
    ({"max_rework": 1}, {("a", "reviewer"): ["rework", "rework"]}, "max_rework"),
    ({"max_dispatches": 1}, None, "max_dispatches"),
])
def test_budgets_exhaust(wf_root, budget, script, which):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", {"a": {"budget": budget}})
    out, _ = _run(wf_root, script)
    st = _status(wf_root)
    assert out == "failed" and st["reason"] == "budget_exhausted" and which in st["error"]


def test_on_exhausted_blocked(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", {"a": {"budget": {"max_dispatches": 1, "on_exhausted": "blocked"}}})
    out, _ = _run(wf_root)
    assert out == "failed" and _status(wf_root)["status"] == "blocked"


def test_node_status_only_for_orchestrator_and_read_only(wf_root):
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "t-wf", ["a"])
    seen, holder = {}, []

    def probe(req, call):
        seen["status"] = call("node_status", {})
        seen["again"] = call("node_status", {})
        tool, args = holder[0]._orchestrator(req, "auto")
        call(tool, args)
        return call.result()

    def grab(req):
        if not holder:
            holder.append(driver_ref[0])

    driver_ref = []
    orig = FakeDriver.__init__

    def init(self, *a, **k):
        orig(self, *a, **k)
        driver_ref.append(self)

    FakeDriver.__init__ = init
    try:
        out, d = _run(wf_root, {("a", "orchestrator"): ["auto", "auto", probe]}, on_turn=grab)
    finally:
        FakeDriver.__init__ = orig
    assert out == "completed"
    st = seen["status"]
    assert st == seen["again"]  # reading does not mutate
    assert {"budget", "last_verdict", "messages"} <= set(st) or {"budget", "last_verdict"} <= set(st)
    assert st["last_verdict"]["decision"] == "allow_submit"
    assert st["budget"]["max_dispatches"]["used"] == 2
    for req in d.reqs:
        ctx = _ctx(req)
        if req.agent == "orchestrator":
            assert ctx["node_status"]
        else:
            assert not ctx.get("node_status")
            assert "node_status" not in ctx["visible_tools"] and "deliver" not in ctx["visible_tools"]


def test_same_node_ids_in_two_workflows_are_isolated(wf_root):
    """O6: runs/<workflow>/<node>/ and model key {workflow}/{node}.{agent}."""
    from tests.t_workflow.conftest import make_workflow

    make_workflow(wf_root, "w1", ["a"])
    make_workflow(wf_root, "w2", ["a"])
    agent_models.save(wf_root, "w1", "a", "writer", "prov/m1", "high")
    _, n1 = load_workflow(wf_root, "w1")
    _, n2 = load_workflow(wf_root, "w2")
    ov = agent_models.load(wf_root)
    a1 = agent_models.apply(n1, ov)[0].agent("writer")
    a2 = agent_models.apply(n2, ov)[0].agent("writer")
    assert (a1.model, a1.thinking) == ("prov/m1", "high") and a2.model != "prov/m1"
    assert agent_models.key("w1", "a", "writer") == "w1/a.writer"
    assert _run(wf_root, wid="w1")[0] == "completed"
    assert _status(wf_root, "w1/a")["workflow"] == "w1" and not (wf_root / "workspace/runs/w2").exists()
    assert _run(wf_root, wid="w2")[0] == "completed"
    assert _status(wf_root, "w2/a")["workflow"] == "w2"
