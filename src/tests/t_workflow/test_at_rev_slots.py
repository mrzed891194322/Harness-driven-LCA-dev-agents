"""P2: at_rev preserves produce.output and other fields (§5.4)."""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.workflow.config import Produce, load_workflow
from backend.workflow.revisions import at_rev

REPO = Path(__file__).resolve().parents[3]
FIXTURE_ORCH = REPO / "src/tests/fixtures/workflows/trio/harness/workflows/orchestrations/fixture-trio.yaml"


def test_at_rev_keeps_output_field(tmp_path: Path):
    _, nodes = load_workflow(REPO, str(FIXTURE_ORCH.relative_to(REPO)))
    node = nodes[0]
    node = node.model_copy(
        update={
            "produces": [
                Produce(path="bom/bom.json", spec="harness/specs/bom.yaml", output="main"),
            ]
        }
    )
    art = tmp_path / "artifacts"
    art.mkdir()
    rev_node = at_rev(art, node, 1)
    assert rev_node.produces[0].output == "main"
    assert rev_node.produces[0].spec == "harness/specs/bom.yaml"
    assert ".rev1" in rev_node.produces[0].path