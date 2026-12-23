import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from tests.t_harness.spec_runtime.lca_gate import Stage, project  # noqa: F401

PACKAGE = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name,template", [("lca_report", "report"), ("calculation-plan", "calculation-plan")])
@pytest.mark.parametrize("case", ["valid", "invalid"])
def test_report_source_schema(name, template, case):
    owner = PACKAGE if template == "report" else PACKAGE.parent / "lca-analysis"
    schema = json.loads((owner / f"template/{template}.schema.json").read_bytes())
    doc = json.loads((PACKAGE / f"tests/source_trace/{case}/{name}.json").read_bytes())
    errors = list(Draft202012Validator(schema).iter_errors(doc))
    assert [e.validator for e in errors] == (["additionalProperties"] if case == "invalid" else [])


@pytest.mark.parametrize(
    "case,code",
    [
        ("legacy", None),
        ("valid", None),
        ("product_system", None),
        ("upstream_doi", None),
        ("remote", None),
        ("line_zero", "report_evidence_locator_invalid"),
        ("line_reversed", "report_evidence_locator_invalid"),
        ("lines", "report_evidence_locator_invalid"),
        ("missing_file", "report_evidence_locator_invalid"),
        ("calc", "report_plan_calc_id_not_found"),
        ("conflict", "report_provenance_nature_conflict"),
        ("doi", "report_unverified_citation"),
    ],
)
def test_report_source_trace(project, case, code):
    turn = Stage(project, "lca-report")
    if case != "legacy":
        source = project / "workspace/input/knowledge/uploads/meter.md"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("批量 2 件\n2000 g，合成系数 10.1234/fixture")
        fixture = PACKAGE / "tests/source_trace/valid"
        calc = json.loads((fixture / "calculation-plan.json").read_bytes())
        report = json.loads((fixture / "lca_report.json").read_bytes())
        evidence = report["evidence"][-1]
        claim = report["provenance"][0]
        if case == "product_system":
            del calc["calculations"][0]["id"]
            claim["based_on_plan_calc_id"] = "ps-a"
        if case == "upstream_doi":
            evidence["doi"] = "10.5678/upstream"
            upstream = turn.folder.parent / "mapping/mapping.json"
            upstream.parent.mkdir()
            upstream.write_text('{"items":[{"item_id":"B1","source_trace":{"citation":{"doi":"10.5678/upstream"}}}]}')
        if case == "remote":
            evidence["path"] = "https://example.org/reference"
        if case in ("line_zero", "line_reversed", "lines"):
            evidence["locator"] = {"line_zero": "#L0", "line_reversed": "#L2-L1", "lines": "#L1-L3"}[case]
        if case == "missing_file":
            evidence["path"] = "workspace/input/bom/absent.md"
        if case == "calc":
            claim["based_on_plan_calc_id"] = "absent"
        if case == "conflict":
            claim["data_nature"] = "inferred"
        if case == "doi":
            evidence["doi"] = "10.1234/absent"
        turn.save("report_json", report)
        turn.save("calc_plan", calc)
    turn.render()
    upstream = turn.art / "mapping/mapping.json"
    reply = turn.gate(inputs={"mapping_json": upstream} if upstream.is_file() else {})
    assert reply["accepted"], reply
    assert [(f["severity"], f["code"]) for f in reply["warnings"]] == ([("warn", code)] if code else [])
