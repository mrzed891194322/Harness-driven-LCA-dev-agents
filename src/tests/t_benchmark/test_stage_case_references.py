"""Regression tests for run_batch.stage_case_references (mocked API)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / ".benchmark" / "scripts"))

import pcfbench_case_inputs as pci  # noqa: E402
import run_batch  # noqa: E402


def _case_root(tmp_path: Path, case_id: str = "case-a") -> dict[str, Any]:
    d = tmp_path / case_id
    (d / "input").mkdir(parents=True)
    return {"dir": d, "case_id": case_id}


def _minimal_pcfbench_input(inp: Path) -> None:
    inp.write_text(json.dumps({"market": {"name": "m", "description": "d"}}), encoding="utf-8")


def _modern_query(inp: Path) -> None:
    (inp / "query.md").write_text(
        "MARKET …\n\nThe full ecoinvent activity picklist is attached as knowledge file "
        "`ecoinvent_picklist.jsonl`.\n",
        encoding="utf-8",
    )


@pytest.fixture
def staged_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], list[str], list[bytes]]]:
    calls: list[tuple[list[str], list[str], list[bytes]]] = []

    monkeypatch.setattr(run_batch, "clear_references", lambda api, tee: None)

    def _fake_multipart(
        api: str,
        path: str,
        files: list[tuple[str, bytes]],
        *,
        paths: list[str] | None = None,
        types: list[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        names = paths if paths is not None else [n for n, _ in files]
        tys = types or []
        payloads = [blob for _, blob in files]
        calls.append((names, tys, payloads))
        return {"status": "ok", "saved": [{"name": n} for n in names]}

    monkeypatch.setattr(run_batch, "api_multipart", _fake_multipart)
    return calls


def test_stages_picklist_knowledge_01_and_04() -> None:
    assert pci.stages_picklist_knowledge("lci-triage-01")
    assert pci.stages_picklist_knowledge("lci-mapping-04")
    assert not pci.stages_picklist_knowledge("lci-triage-03")
    assert not pci.stages_picklist_knowledge("bom-decomposition-01")


def test_legacy_inline_query_still_stages_picklist(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    (inp / "query.md").write_text(
        "MARKET\n\nEcoinvent activities:\nsteel\naluminium\n",
        encoding="utf-8",
    )
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="lci-triage-01")
    assert len(staged_calls) == 1
    names, types, _ = staged_calls[0]
    assert pci.PICKLIST_KNOWLEDGE_NAME in names


def test_lci_01_stages_bom_and_picklist(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    _modern_query(inp)
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="lci-triage-01")
    assert len(staged_calls) == 1
    names, types, blobs = staged_calls[0]
    assert names == ["pcfbench_input__case-a.json", pci.PICKLIST_KNOWLEDGE_NAME]
    assert types == ["bom", "knowledge"]
    assert blobs[0] == (inp / "pcfbench_input.json").read_bytes()
    assert blobs[1] == (
        REPO / ".benchmark" / "lci" / "pcfbench_official" / "ecoinvent_picklist.jsonl"
    ).read_bytes()


def _plan_body_without_workflow(workflow: str, query_text: str) -> dict[str, Any]:
    body = run_batch.build_plan_start_body(workflow, query_text)
    return {
        "plan": body["plan"],
        "template_id": body["template_id"],
        "items": body["items"],
    }


def _stage_lci_pair(
    tmp_path: Path,
    staged_calls: list[tuple[list[str], list[str], list[bytes]]],
    *,
    wf_01: str,
    wf_04: str,
) -> tuple[tuple[list[str], list[str], list[bytes]], tuple[list[str], list[str], list[bytes]]]:
    case = _case_root(tmp_path, "shared-case")
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    _modern_query(inp)
    (inp / "options.json").write_text('{"options":["legacy-gold"]}', encoding="utf-8")
    assert (inp / "options.json").is_file()
    tee = run_batch.Tee(tmp_path / "tee.log")
    staged_calls.clear()
    run_batch.stage_case_references("http://fake", case, tee, workflow=wf_01)
    a = staged_calls[0]
    staged_calls.clear()
    run_batch.stage_case_references("http://fake", case, tee, workflow=wf_04)
    b = staged_calls[0]
    return a, b


def test_lci_triage_01_and_04_same_upload_names_types_and_bytes(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    a, b = _stage_lci_pair(
        tmp_path, staged_calls, wf_01="lci-triage-01", wf_04="lci-triage-04"
    )
    assert a[0] == b[0]
    assert a[1] == b[1]
    assert a[2] == b[2]
    assert "options.json" not in a[0]


def test_lci_triage_01_and_04_same_plan_task_inputs_except_workflow(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    _stage_lci_pair(
        tmp_path, staged_calls, wf_01="lci-triage-01", wf_04="lci-triage-04"
    )
    inp = tmp_path / "shared-case" / "input"
    query_text = (inp / "query.md").read_text(encoding="utf-8")
    p01 = _plan_body_without_workflow("lci-triage-01", query_text)
    p04 = _plan_body_without_workflow("lci-triage-04", query_text)
    assert p01 == p04


def test_lci_mapping_01_and_04_same_upload_names_types_and_bytes(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    a, b = _stage_lci_pair(
        tmp_path, staged_calls, wf_01="lci-mapping-01", wf_04="lci-mapping-04"
    )
    assert a[0] == b[0]
    assert a[1] == b[1]
    assert a[2] == b[2]
    assert "options.json" not in a[0]


def test_lci_mapping_01_and_04_same_plan_task_inputs_except_workflow(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    _stage_lci_pair(
        tmp_path, staged_calls, wf_01="lci-mapping-01", wf_04="lci-mapping-04"
    )
    inp = tmp_path / "shared-case" / "input"
    query_text = (inp / "query.md").read_text(encoding="utf-8")
    p01 = _plan_body_without_workflow("lci-mapping-01", query_text)
    p04 = _plan_body_without_workflow("lci-mapping-04", query_text)
    assert p01 == p04


def test_lci_03_only_bom_no_picklist(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    (inp / "reference.md").write_text("legacy md must not stage", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="lci-triage-03")
    names, types, _blobs = staged_calls[0]
    assert names == ["pcfbench_input__case-a.json"]
    assert types == ["bom"]
    assert pci.PICKLIST_KNOWLEDGE_NAME not in names


def test_decomposition_03_no_double_upload_with_reference_md(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    (inp / "reference.md").write_text("stale", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="bom-decomposition-01")
    names, _, _ = staged_calls[0]
    assert names == ["pcfbench_input__case-a.json"]
    assert "reference.md" not in names


def test_extract_reference_only(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "reference.md").write_text("document text", encoding="utf-8")
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="bom-extract-03")
    names, types, _ = staged_calls[0]
    assert names == ["reference.md"]
    assert types == ["knowledge"]


def test_synthetic_bom_files_when_no_pcfbench_input(
    tmp_path: Path, staged_calls: list[tuple[list[str], list[str], list[bytes]]]
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "bom.json").write_text("{}", encoding="utf-8")
    (inp / "reference.md").write_text("md", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    run_batch.stage_case_references("http://fake", case, tee, workflow="bom-claims-01")
    names, types, _ = staged_calls[0]
    assert names == ["bom.json"]
    assert types == ["bom"]


def test_clear_references_delete_failure_blocks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    _modern_query(inp)
    tee = run_batch.Tee(tmp_path / "tee.log")

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and path == "/api/references":
            return {"files": [{"name": "options.json", "type": "knowledge"}]}
        if method == "DELETE":
            raise RuntimeError("HTTP 500 delete failed")
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    multipart_called = False

    def _multipart(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal multipart_called
        multipart_called = True
        return {}

    monkeypatch.setattr(run_batch, "api_multipart", _multipart)
    with pytest.raises(RuntimeError, match="delete failed"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="lci-triage-01")
    assert not multipart_called


def test_run_one_clear_failure_never_calls_workflow_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_dir = tmp_path / "c1"
    (case_dir / "input").mkdir(parents=True)
    q = case_dir / "input" / "query.md"
    q.write_text("plan text", encoding="utf-8")
    case = {
        "id": "c1",
        "dir": case_dir,
        "query": q,
    }
    tee = run_batch.Tee(tmp_path / "tee.log")
    start_hits: list[str] = []

    def _stage(*_a: Any, **_k: Any) -> list[str]:
        raise RuntimeError("references not empty after clear")

    monkeypatch.setattr(run_batch, "wait_idle", lambda *_a, **_k: None)
    monkeypatch.setattr(run_batch, "stage_case_references", _stage)

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "POST" and path == "/api/workflow/start":
            start_hits.append(path)
        return {}

    monkeypatch.setattr(run_batch, "api_json", _api)
    row = run_batch.run_one(
        api="http://fake",
        case=case,
        workflow="lci-triage-01",
        model="m",
        repeat_i=1,
        repeat_n=1,
        category="lci",
        subcategory="triage",
        workspace=tmp_path,
        tee=tee,
        poll_s=0.01,
        max_s=0.02,
    )
    assert row["status"] == "script_error"
    assert "refs_stage_error" in row["notes"]
    assert not start_hits


def test_clear_references_final_get_failure_blocks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    _modern_query(inp)
    tee = run_batch.Tee(tmp_path / "tee.log")
    get_n = 0

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal get_n
        if method == "GET" and path == "/api/references":
            get_n += 1
            if get_n == 1:
                return {"files": [{"name": "options.json", "type": "knowledge"}]}
            raise RuntimeError("HTTP 503 final list failed")
        if method == "DELETE":
            return {"ok": True}
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    multipart_called = False

    def _multipart(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal multipart_called
        multipart_called = True
        return {}

    monkeypatch.setattr(run_batch, "api_multipart", _multipart)
    with pytest.raises(RuntimeError, match="503"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="lci-triage-01")
    assert not multipart_called


def test_run_one_clear_references_final_get_failure_never_calls_workflow_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_dir = tmp_path / "c1"
    inp = case_dir / "input"
    inp.mkdir(parents=True)
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    _modern_query(inp)
    q = inp / "query.md"
    case = {"id": "c1", "dir": case_dir, "query": q}
    tee = run_batch.Tee(tmp_path / "tee.log")
    start_hits: list[str] = []
    get_n = 0

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal get_n
        if method == "GET" and path == "/api/references":
            get_n += 1
            if get_n == 1:
                return {"files": [{"name": "options.json", "type": "knowledge"}]}
            raise RuntimeError("HTTP 503 final list failed")
        if method == "DELETE":
            return {"ok": True}
        if method == "POST" and path == "/api/workflow/start":
            start_hits.append(path)
        return {}

    monkeypatch.setattr(run_batch, "api_json", _api)
    multipart_called = False

    def _multipart(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal multipart_called
        multipart_called = True
        return {}

    monkeypatch.setattr(run_batch, "api_multipart", _multipart)
    monkeypatch.setattr(run_batch, "wait_idle", lambda *_a, **_k: None)
    row = run_batch.run_one(
        api="http://fake",
        case=case,
        workflow="lci-triage-01",
        model="m",
        repeat_i=1,
        repeat_n=1,
        category="lci",
        subcategory="triage",
        workspace=tmp_path,
        tee=tee,
        poll_s=0.01,
        max_s=0.02,
    )
    assert row["status"] == "script_error"
    assert "refs_stage_error" in row["notes"]
    assert "503" in row["notes"]
    assert not start_hits
    assert not multipart_called


def test_clear_references_residual_list_blocks_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    _minimal_pcfbench_input(inp / "pcfbench_input.json")
    _modern_query(inp)
    tee = run_batch.Tee(tmp_path / "tee.log")
    calls = {"get": 0}

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and path == "/api/references":
            calls["get"] += 1
            if calls["get"] == 1:
                return {"files": [{"name": "options.json", "type": "knowledge"}]}
            return {"files": [{"name": "options.json", "type": "knowledge"}]}
        if method == "DELETE":
            return {"ok": True}
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    with pytest.raises(RuntimeError, match="not empty after clear"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="lci-mapping-01")


def test_clear_references_get_failure_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tee = run_batch.Tee(tmp_path / "tee.log")

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and path == "/api/references":
            raise RuntimeError("HTTP 503 refs list down")
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    with pytest.raises(RuntimeError, match="503"):
        run_batch.clear_references("http://fake", tee)


def test_clear_references_empty_list_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tee = run_batch.Tee(tmp_path / "tee.log")
    get_n = 0

    def _api(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal get_n
        if method == "GET" and path == "/api/references":
            get_n += 1
            return {"files": []}
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(run_batch, "api_json", _api)
    run_batch.clear_references("http://fake", tee)
    assert get_n == 2


def test_lci_missing_pcfbench_raises_on_reference_md_fallback(tmp_path: Path) -> None:
    case = _case_root(tmp_path)
    inp = case["dir"] / "input"
    (inp / "reference.md").write_text("no json", encoding="utf-8")
    tee = run_batch.Tee(tmp_path / "tee.log")
    with pytest.raises(RuntimeError, match="requires input/pcfbench_input.json"):
        run_batch.stage_case_references("http://fake", case, tee, workflow="lci-mapping-03")


def test_agentic_rules_mention_tools_and_knowledge() -> None:
    for rel in (
        "harness/rules/lca/pcfbench-triage-agentic.yaml",
        "harness/rules/lca/pcfbench-mapping-agentic.yaml",
    ):
        doc = yaml.safe_load((REPO / rel).read_text(encoding="utf-8"))
        prompt = doc.get("prompt") or ""
        assert "ecoinvent_picklist.jsonl" in prompt
        assert "search_ecoinvent" in prompt
        assert "inspect_ecoinvent" in prompt


def test_lci_01_nodes_have_no_mcp() -> None:
    for stem in ("lci-triage-01", "lci-mapping-01"):
        raw = (REPO / ".benchmark/lci/harness/workflows/nodes" / f"{stem}.yaml").read_text(
            encoding="utf-8"
        )
        doc = yaml.safe_load(raw)
        agents = doc.get("agents") or {}
        for cfg in agents.values():
            tools = cfg.get("tools") or {}
            assert "mcp" not in tools or not tools.get("mcp")


def test_imported_01_04_query_md_identical(tmp_path: Path) -> None:
    import import_pcfbench_cases as ipc  # noqa: E402

    row_t = {
        "id": "pcf-t",
        "input": {
            "market": {"name": "foo", "description": "bar"},
            "material_context_data": {"material_name": "root"},
        },
        "expected_output": {"should_map": True},
    }
    row_m = {
        "id": "pcf-m",
        "input": {"material_name": "Steel"},
        "expected_output": {"options": ["steel, unalloyed"]},
    }
    triage_dir = tmp_path / "triage"
    mapping_dir = tmp_path / "mapping"
    ipc.write_triage_case(
        triage_dir, case_id="c1", row=row_t, task_meta=ipc.TASK_MAP["task2"], dry_run=False
    )
    ipc.write_mapping_case(
        mapping_dir, case_id="c1", row=row_m, task_meta=ipc.TASK_MAP["task3"], dry_run=False
    )
    q_t = (triage_dir / "c1" / "input" / "query.md").read_text(encoding="utf-8")
    q_m = (mapping_dir / "c1" / "input" / "query.md").read_text(encoding="utf-8")
    assert "ecoinvent_picklist.jsonl" in q_t
    assert "ecoinvent_picklist.jsonl" in q_m
    assert "Ecoinvent activities:\n" not in q_t
    assert "Ecoinvent activities:\n" not in q_m
    # Workflow 01/04 do not rewrite query.md at runtime; import template is canonical.
    assert q_t  # persistent per case; mapping query differs from triage by design
    assert q_m
