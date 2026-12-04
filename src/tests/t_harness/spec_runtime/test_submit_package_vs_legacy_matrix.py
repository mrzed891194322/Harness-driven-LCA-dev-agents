from pathlib import Path

import pytest

from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.binding import compile_binding
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate, normalize_submit_payload

ROOT = Path(__file__).resolve().parents[4]
LEGACY = "harness/specs/summary.yaml"
ORCH = "harness/specs/orchestrate"
HANDOFF = "harness/specs/exec-handoff"
SEARCH = "src/tests/fixtures/spec_roots/ext/literature-search"
ART = ["bom/bom.json"]


@pytest.mark.parametrize("ref,route,fields,ok", [
    (LEGACY, "done", {"summary": "ok"}, False),
    (LEGACY, "done", {"summary": "ok", "artifacts": ART}, True),
    (LEGACY, "done", {"summary": "ok", "artifacts": ART, "handoff": "n"}, False),
    (HANDOFF, "done", {"summary": "草稿就绪", "handoff": "请核对表2"}, True),
    (ORCH, "done", {"summary": "收工"}, False),
    (ORCH, "assign_executor", {"summary": "派工", "task": {"goal": "提取BOM"}}, True),
    *((ref, "blocked", {"reason": "短" * 19}, False) for ref in (LEGACY, ORCH, HANDOFF, SEARCH)),
    (SEARCH, "blocked", {"reason": "足" * 20}, True),
])
def test_bound_schema_collision(ref, route, fields, ok):
    binding = compile_binding(load_spec(ROOT, ref), [route], root=ROOT)
    decision = evaluate(binding, {"status": route, **fields}, {"produces": [{"path": ART[0]}]}, check_files=False)
    assert decision.ok == ok
    assert {f.code for f in decision.findings} == (set() if ok else {"outcome_field_missing"})


# T1-04 fix: a known submit field sent with a route that does not use it is dropped with a
# warning (not a rejection, so it does not count toward max_rejections); the archived payload
# no longer carries it. Unknown keys still fail the schema and ``forbidden`` keys still reject.
@pytest.mark.parametrize("ref,route,fields,dropped", [
    (HANDOFF, "done", {"summary": "草稿就绪", "reason": "原" * 20}, ["reason"]),
    (ORCH, "assign_executor", {"summary": "派工", "artifacts": ART}, ["artifacts"]),
    (ORCH, "assign_reviewer", {"summary": "送审", "task": {"goal": "审BOM"}}, ["task"]),
    (LEGACY, "done", {"summary": "ok", "artifacts": ART, "target_node": "x"}, ["target_node"]),
    (LEGACY, "blocked", {"reason": "足" * 20, "summary": "s", "artifacts": ART}, ["artifacts", "summary"]),
])
def test_field_outside_outcome_dropped_with_warning(ref, route, fields, dropped):
    binding = compile_binding(load_spec(ROOT, ref), [route], root=ROOT)
    raw = {"status": route, **fields}
    decision = evaluate(binding, raw, {"produces": [{"path": ART[0]}]}, check_files=False)
    assert decision.ok
    warns = [f for f in decision.findings if f.code == "outcome_field_dropped"]
    assert [f.severity for f in warns] == ["warn"] * len(dropped)
    assert sorted(f.msg.split(":", 1)[0] for f in warns) == dropped
    assert {f.code for f in decision.findings} == {"outcome_field_dropped"}
    archived = normalize_submit_payload(binding, raw, mode="tool")
    assert not set(dropped) & set(archived)
    assert archived["status"] == route


def test_unknown_field_still_rejected():
    binding = compile_binding(load_spec(ROOT, ORCH), ["assign_reviewer"], root=ROOT)
    decision = evaluate(binding, {"status": "assign_reviewer", "summary": "送审", "bogus": 1},
                        {"produces": [{"path": ART[0]}]}, check_files=False)
    assert not decision.ok
    assert {f.code for f in decision.findings} == {"outcome_field_missing"}
