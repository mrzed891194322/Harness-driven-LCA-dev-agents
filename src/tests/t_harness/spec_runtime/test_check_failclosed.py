"""Fail-closed on crashed legacy checks (§3.6.4)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from backend.workflow import layout
from backend.workflow.checks import register_check
from backend.workflow.config import Spec
from harness.tools.shared.spec_runtime.evaluate import evaluate_outputs


def _node():
    return SimpleNamespace(
        produces=[SimpleNamespace(spec="s", path="bom/c.json", output="main")],
        requires=[],
        id="n1",
        run_key="n1",
        rev=0,
    )


@register_check("p3_boom")
def _boom(*_a, **_k):
    raise RuntimeError("boom")


def test_check_crashed_surfaces_as_block(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "artifacts").mkdir(parents=True)
    node = _node()
    path = layout.produce_target(ws, node, "bom/c.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"claims": []}), encoding="utf-8")
    spec = Spec(id="x", prompt="p", checks=[{"id": "p3_boom"}])
    errs = evaluate_outputs(ws, node, {"s": spec}, schema=False, checks=True)
    assert errs and "check_crashed" not in errs[0]  # message shape matches legacy
    assert any("执行失败" in e for e in errs)