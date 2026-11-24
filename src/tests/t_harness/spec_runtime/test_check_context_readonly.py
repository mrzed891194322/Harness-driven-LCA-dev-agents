"""CheckContext readonly and escape behavior (§3.6.2)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.workflow import layout
from backend.workflow.config import Spec
from harness.tools.shared.spec_runtime.api import OutputReaders
from harness.tools.shared.spec_runtime.context import build_check_context


def _node():
    return SimpleNamespace(
        produces=[SimpleNamespace(spec="s", path="out/x.json", output="main")],
        requires=[],
        id="n1",
        run_key="n1",
        rev=0,
    )


def test_escape_disables_reads():
    spec = Spec(id="x", prompt="p", format="package", form="workspace", outputs={"main": {}})
    ctx = build_check_context(Path("/tmp"), _node(), spec, {"s": spec}, escape=True)
    reader = ctx.outputs["main"]
    assert reader.disabled
    with pytest.raises(RuntimeError, match="escape_check_reads_files"):
        reader.read_text()


def test_input_mutated_after_touch(tmp_path: Path):
    ws = tmp_path / "ws"
    art = ws / "artifacts"
    art.mkdir(parents=True)
    node = _node()
    target = layout.produce_target(ws, node, "out/x.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}", encoding="utf-8")
    spec = Spec(id="x", prompt="p", format="legacy", form="workspace")
    reader = OutputReaders(root=target, slot="main")
    reader.read_text()
    target.write_text(json.dumps({"a": 1}), encoding="utf-8")
    reader._check(target)
    mut = reader.consume_mutations()
    assert mut and mut[0].code == "input_mutated"