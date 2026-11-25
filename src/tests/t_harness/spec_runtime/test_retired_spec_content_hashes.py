"""Regression: no package_hash / rules_hash on fresh contract artifacts (post user decision)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from backend.workflow.config import load_spec, load_workflow
from backend.workflow.inject import Injector, write_session_injection_doc
from backend.workflow.submit_archive import archive_submit
from harness.tools.shared.spec_runtime.binding import binding_out_edges, compile_binding
from harness.tools.shared.spec_runtime.work_context import build_work_context

REPO = Path(__file__).resolve().parents[4]
SCRIPT = REPO / "src/scripts/dev/snapshot_prompts.py"
_RETIRED = frozenset({"package_hash", "rules_hash"})


def _walk_no_retired(obj: object, *, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            here = f"{path}.{key}" if path else key
            if key in _RETIRED:
                hits.append(here)
            hits.extend(_walk_no_retired(val, path=here))
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            hits.extend(_walk_no_retired(val, path=f"{path}[{i}]"))
    return hits


def test_spec_model_has_no_retired_fields():
    spec = load_spec(REPO, "harness/specs/summary.yaml")
    assert "package_hash" not in type(spec).model_fields
    assert "rules_hash" not in type(spec).model_fields


def test_product_python_has_no_package_drift_gate():
    for base in (REPO / "src", REPO / "harness"):
        for path in base.rglob("*.py"):
            if "tests" in path.parts or path.name.startswith("test_"):
                continue
            text = path.read_text(encoding="utf-8")
            assert "package_drift" not in text, path


def test_fresh_spec_bindings_no_retired_hashes(tmp_path: Path):
    out = tmp_path / "snap"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    folder = out / "spec_binding"
    for path in sorted(folder.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        hits = _walk_no_retired(doc)
        assert not hits, f"{path.name}: {hits}"


def test_injection_json_no_retired_hashes(tmp_path: Path):
    _, nodes = load_workflow(REPO, "demo-single")
    node = nodes[0]
    specs = {p.spec: load_spec(REPO, p.spec) for p in node.produces if p.spec}
    inj = Injector(REPO)
    user = inj(node, "executor", 1, None, specs)
    report = inj.build_session_injection_report(
        node, "executor", attempt=1, user_prompt=user, run_id="no-retired-hash"
    )
    hits = _walk_no_retired(report)
    assert not hits, hits
    ws = tmp_path / "workspace"
    ws.mkdir()
    dest = write_session_injection_doc(REPO, report, workspace=ws)
    on_disk = json.loads((dest / "injection.json").read_text(encoding="utf-8"))
    assert not _walk_no_retired(on_disk)


def test_work_context_no_retired_hashes(tmp_path: Path):
    _, nodes = load_workflow(REPO, "demo-single")
    node = nodes[0]
    spec = node.spec_binding(REPO, "executor")
    edges = binding_out_edges(node, "executor", spec)
    binding_doc = compile_binding(spec, edges, root=REPO).to_dict()
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = build_work_context(
        REPO,
        ws,
        node,
        "executor",
        specs={},
        round_no=1,
        binding_doc=binding_doc,
    )
    assert not _walk_no_retired(ctx)


def test_archived_submit_json_no_retired_hashes(tmp_path: Path):
    agent_dir = tmp_path / "executor"
    payload = {"status": "done", "route": "ok"}
    path = archive_submit(agent_dir, 1, payload)
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert not _walk_no_retired(doc)