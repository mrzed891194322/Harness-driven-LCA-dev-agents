"""outputs_digest directory slot sensitivity (§3.8.2)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from harness.tools.shared.spec_runtime.digest import outputs_digest


def _node(path: str):
    return SimpleNamespace(
        produces=[SimpleNamespace(spec="s", path=path, output="main")],
        requires=[],
        id="n1",
        run_key="n1",
        rev=0,
    )


def _spec():
    from backend.workflow.config import Spec

    return Spec(id="dir-spec", prompt="p", format="legacy", form="workspace")


def test_dir_slot_digest_changes_on_any_file(tmp_path: Path):
    ws = tmp_path / "ws"
    art = ws / "artifacts" / "mapping" / "LCI"
    art.mkdir(parents=True)
    (art / "a.json").write_text("{}", encoding="utf-8")
    node = _node("mapping/LCI")
    specs = {"s": _spec()}
    d1 = outputs_digest(ws, node, specs)
    (art / "b.json").write_text(json.dumps({"x": 1}), encoding="utf-8")
    d2 = outputs_digest(ws, node, specs)
    assert d1 != d2