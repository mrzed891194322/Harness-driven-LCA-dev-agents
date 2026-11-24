"""P2: produces[].output must cover package delivery.outputs (§3.3)."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from backend.workflow.config import ConfigError, load_workflow

REPO = Path(__file__).resolve().parents[3]
PKG_SPEC = "src/tests/fixtures/specs/pkg_workspace_ok"


def _inline_trio_node(produces: list[dict]) -> Path:
    orch = REPO / "src/tests/fixtures/workflows/trio/harness/workflows/orchestrations/fixture-trio.yaml"
    data = yaml.safe_load(orch.read_text(encoding="utf-8"))
    nodes = [
        {
            "id": "pkg-slot-test",
            "agents": {"executor": "executor", "reviewer": "reviewer"},
            "produces": produces,
        }
    ]
    data = {**data, "nodes": nodes}
    path = Path(__file__).parent / "_fixture_pkg_slots_orch.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def test_produces_slots_incomplete():
  path = _inline_trio_node([{"path": "artifacts/x.json", "spec": PKG_SPEC, "output": "main"}])
  try:
    with pytest.raises(ConfigError, match="produces_slots_incomplete"):
      load_workflow(REPO, str(path.relative_to(REPO)))
  finally:
    path.unlink(missing_ok=True)


def test_produces_slots_complete():
  path = _inline_trio_node(
    [
      {"path": "artifacts/x.json", "spec": PKG_SPEC, "output": "main"},
      {"path": "artifacts/y.json", "spec": PKG_SPEC, "output": "extra"},
    ]
  )
  try:
    _, nodes = load_workflow(REPO, str(path.relative_to(REPO)))
    assert nodes[0].produces[0].output == "main"
  finally:
    path.unlink(missing_ok=True)