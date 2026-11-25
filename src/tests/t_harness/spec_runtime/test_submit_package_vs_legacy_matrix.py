from pathlib import Path

import pytest

from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.binding import compile_binding
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate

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
    (HANDOFF, "done", {"summary": "草稿就绪", "reason": "原" * 20}, False),
    (ORCH, "done", {"summary": "收工"}, False),
    (ORCH, "assign_executor", {"summary": "派工", "task": {"goal": "提取BOM"}}, True),
    (ORCH, "assign_executor", {"summary": "派工", "artifacts": ART}, False),
    (ORCH, "assign_reviewer", {"summary": "送审", "task": {"goal": "审BOM"}}, False),
    *((ref, "blocked", {"reason": "短" * 19}, False) for ref in (LEGACY, ORCH, HANDOFF, SEARCH)),
    (SEARCH, "blocked", {"reason": "足" * 20}, True),
])
def test_bound_schema_collision(ref, route, fields, ok):
    binding = compile_binding(load_spec(ROOT, ref), [route], root=ROOT)
    decision = evaluate(binding, {"status": route, **fields}, {"produces": [{"path": ART[0]}]}, check_files=False)
    assert decision.ok == ok
    assert {f.code for f in decision.findings} == (set() if ok else {"outcome_field_missing"})
