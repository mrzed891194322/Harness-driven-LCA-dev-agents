"""#2: SessionLaunchSpec has one Python source; exported schema/TS stay in sync; built specs validate."""

from __future__ import annotations

import json
import subprocess
import sys

import jsonschema

from tests.conftest import PROJECT_ROOT as REPO

SCRIPT = REPO / "src/scripts/export_contracts.py"
SCHEMA = REPO / "src/backend/core/contracts/session_launch_spec.schema.json"


def test_exported_contracts_match_committed_files():
    p = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p.returncode == 0, p.stdout + p.stderr


def test_launch_specs_validate_against_schema(tmp_path):
    from backend.lca.control import Control
    from backend.lca.pi import launch_spec
    from backend.lca.storage import Project

    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    p = Project(tmp_path, "project")
    spec = dict(
        project_id="project",
        node_id="main",
        run_id="r",
        workflow="wf",
        delivery={"by": "one"},
        sources=[],
        agents={
            "one": {"model": "provider/model", "prompt": "test", "write": ["main"]}
        },
    )
    launch = launch_spec(
        tmp_path,
        Control(p, spec, "one", tmp_path / "turn"),
        tmp_path / "agent",
        tmp_path / "session.jsonl",
        1,
    )
    payload = launch.to_dict()
    jsonschema.validate(payload, schema)
    assert payload["workflow"] == "wf" and "read_grants" in payload["permission_policy"]
    assert not jsonschema.Draft202012Validator(schema).is_valid(
        dict(payload, stage_id="x")
    )
