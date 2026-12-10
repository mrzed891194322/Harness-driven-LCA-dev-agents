"""v6 product gate (§7.2, I8): checks see files only, crash = block (fail closed), mutations are findings."""
from __future__ import annotations

pytest_plugins = ["tests.t_workflow.conftest"]

import json

from harness.tools.shared.spec_runtime.api import OutputReaders
from harness.tools.shared.spec_runtime.package import load_product_package
from harness.tools.shared.spec_runtime.product import check_product
from tests.t_workflow.conftest import make_spec

CRASH = "def check(ctx):\n    raise RuntimeError('boom')\n"


def _gate(root, code, *, severity="block", text="ok\n"):
    pkg = make_spec(root, "t-gate", checks=[{"entry": "checks/c.py:check", "severity": severity}])
    (pkg / "checks/c.py").write_text(code, encoding="utf-8")
    out = root / "workspace/artifacts/g/note.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    spec = load_product_package(root, pkg)
    return check_product(root, spec, outputs={"note_md": out}, workspace=root / "workspace", repo_root=root)


def test_crashing_check_fails_closed_even_when_declared_warn(wf_root):
    gate = _gate(wf_root, CRASH, severity="warn")
    assert [(f.code, f.severity) for f in gate.items] == [("check_crashed", "block")]
    assert gate.block_count == 1


def test_reader_tracks_mutation_after_read(tmp_path):
    target = tmp_path / "x.json"
    target.write_text("{}", encoding="utf-8")
    reader = OutputReaders(root=target, slot="main")
    reader.read_text()
    target.write_text(json.dumps({"a": 1}), encoding="utf-8")
    reader._check(target)
    mut = reader.consume_mutations()
    assert mut and mut[0].code == "input_mutated"


def test_unbound_required_slot_blocks(wf_root):
    pkg = make_spec(wf_root, "t-gate2")
    spec = load_product_package(wf_root, pkg)
    gate = check_product(wf_root, spec, outputs={}, workspace=wf_root / "workspace", repo_root=wf_root)
    assert any(f.code == "slot_unbound" for f in gate.items) and gate.block_count
