"""Agent-visible vs truth-only PCFBench case inputs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / ".benchmark" / "scripts"))

import pcfbench_case_inputs as pci  # noqa: E402


def test_mapping_never_stages_options_json(tmp_path: Path) -> None:
    inp = tmp_path / "input"
    inp.mkdir()
    (inp / "pcfbench_input.json").write_text("{}", encoding="utf-8")
    (inp / "options.json").write_text('{"options":["gold-only"]}', encoding="utf-8")
    visible = pci.agent_visible_input_files(workflow="lci-mapping-01", input_dir=inp)
    assert [p.name for p in visible] == ["pcfbench_input.json"]
    assert pci.legacy_gold_leak_paths(inp)[0].name == "options.json"


def test_triage_only_pcfbench_input(tmp_path: Path) -> None:
    inp = tmp_path / "input"
    inp.mkdir()
    (inp / "pcfbench_input.json").write_text("{}", encoding="utf-8")
    visible = pci.agent_visible_input_files(workflow="lci-triage-01", input_dir=inp)
    assert len(visible) == 1


def test_run_batch_stage_helper_via_import(tmp_path: Path) -> None:
    """run_batch.stage_case_references uses pci — smoke import."""
    sys.path.insert(0, str(REPO / ".benchmark" / "scripts"))
    import run_batch  # noqa: E402

    assert hasattr(run_batch, "pci")


def test_import_query_no_inline_picklist(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO / ".benchmark" / "scripts"))
    import import_pcfbench_cases as ipc  # noqa: E402

    row = {
        "id": "pcf-t",
        "input": {
            "market": {"name": "foo", "description": "bar"},
            "material_context_data": {"material_name": "root"},
        },
        "expected_output": {"should_map": True},
    }
    meta = ipc.TASK_MAP["task2"]
    out = tmp_path / "triage"
    ipc.write_triage_case(
        out,
        case_id="t-01",
        row=row,
        task_meta=meta,
        dry_run=False,
    )
    q = (out / "t-01" / "input" / "query.md").read_text(encoding="utf-8")
    assert "ecoinvent_picklist.jsonl" in q
    assert "Ecoinvent activities:\n" not in q
    assert not (out / "t-01" / "input" / "options.json").exists()
    assert (out / "t-01" / "truth" / "triage.json").is_file()


def test_stage_picklist_knowledge_profile_flags() -> None:
    assert pci.is_pcfbench_knowledge_picklist_profile("lci-triage-01")
    assert pci.is_pcfbench_knowledge_picklist_profile("lci-mapping-01")
    assert not pci.is_pcfbench_knowledge_picklist_profile("lci-triage-04")
    assert pci.is_pcfbench_agentic_profile("lci-mapping-04")
    assert pci.stages_picklist_knowledge("lci-triage-04")
    assert pci.stages_picklist_knowledge("lci-mapping-01")
    assert not pci.stages_picklist_knowledge("lci-triage-03")


def test_import_mapping_writes_no_input_options(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO / ".benchmark" / "scripts"))
    import import_pcfbench_cases as ipc  # noqa: E402

    row = {
        "id": "pcf-x",
        "input": {"material_name": "Steel"},
        "expected_output": {"options": ["steel, unalloyed"]},
    }
    meta = ipc.TASK_MAP["task3"]
    out = tmp_path / "mapping"
    info = ipc.write_mapping_case(
        out,
        case_id="map-test",
        row=row,
        task_meta=meta,
        dry_run=False,
    )
    assert info["kind"] == "mapping"
    case = out / "map-test"
    assert not (case / "input" / "options.json").exists()
    assert (case / "truth" / "mapping.json").is_file()
    assert (case / "truth" / "pcfbench_expected.json").is_file()
    gold = json.loads((case / "truth" / "pcfbench_expected.json").read_text(encoding="utf-8"))
    assert gold["options"] == ["steel, unalloyed"]
    q = (case / "input" / "query.md").read_text(encoding="utf-8")
    assert "ecoinvent_picklist.jsonl" in q
    assert "steel, unalloyed" not in q.split("Material:")[-1]
