"""Read-only picklist check. Synthetic rows only; no truth files and no answers."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from harness.tools.shared.pcfbench_picklist_check.validate import check_picklist

REPO = Path(__file__).resolve().parents[4]


def _pick(path: Path) -> None:
    rows = [
        {
            "activity_uuid_product_uuid": "a",
            "activity_name": "market A for shared label",
            "reference_product_name": "shared label",
            "product_information": "info A " + ("detail " * 40),
        },
        {
            "activity_uuid_product_uuid": "b",
            "activity_name": "market B for shared label",
            "reference_product_name": "shared label",
            "product_information": "info B",
        },
        {
            "activity_uuid_product_uuid": "g",
            "activity_name": "market for chemical",
            "reference_product_name": "chemical",
            "product_information": "broad class",
        },
        {
            "activity_uuid_product_uuid": "c",
            "activity_name": "market for chemical, formulated",
            "reference_product_name": "chemical, formulated",
            "product_information": "closer class",
        },
        {
            "activity_uuid_product_uuid": "w",
            "activity_name": "treatment of waste solids",
            "reference_product_name": "waste solids",
            "product_information": "waste flow",
        },
        {
            "activity_uuid_product_uuid": "s",
            "activity_name": "market for plain substance",
            "reference_product_name": "plain substance",
            "product_information": "single constituent",
        },
        {
            "activity_uuid_product_uuid": "d",
            "activity_name": "market for dry powder",
            "reference_product_name": "dry powder",
            "product_information": "anhydrous solid",
        },
        {
            "activity_uuid_product_uuid": "q",
            "activity_name": "market for aqueous liquid",
            "reference_product_name": "aqueous liquid",
            "product_information": "10% solution",
        },
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    pick = tmp_path / "pick.jsonl"
    _pick(pick)
    art = tmp_path / "artifacts"
    art.mkdir()
    monkeypatch.setenv("PCFB_ECOINVENT_PICKLIST", str(pick))
    monkeypatch.setenv("WORKFLOW_ARTIFACTS_ROOT", str(art))
    return art


def test_exact_full_rows_and_unknown(env: Path) -> None:
    result = check_picklist("feed material", ["shared label", "missing label"], "")
    by_name = {entry["requested_name"]: entry for entry in result["entries"] if entry["role"] == "candidate"}
    assert result["status"] == "checked"
    assert result["forces_reject"] is False
    assert "should_map" not in json.dumps(result)
    matches = by_name["shared label"]["matches"]
    assert [row["activity_name"] for row in matches] == [
        "market A for shared label",
        "market B for shared label",
    ]
    assert matches[0]["product_information"].startswith("info A ")
    assert len(matches[0]["product_information"]) > 200
    assert by_name["missing label"]["found"] is False
    assert by_name["missing label"]["matches"] == []


def test_generic_fallback_sits_beside_closest(env: Path) -> None:
    result = check_picklist("feed material", ["chemical, formulated, specialty"], "")
    roles = [entry["role"] for entry in result["entries"]]
    assert roles == ["candidate", "closest_specific", "generic_fallback"]
    closest = result["entries"][1]["matches"][0]
    generic = result["entries"][2]["matches"][0]
    assert closest["reference_product_name"] == "chemical, formulated"
    assert closest["product_information"] == "closer class"
    assert generic["reference_product_name"] == "chemical"
    assert generic["activity_name"] == "market for chemical"
    assert generic["product_information"] == "broad class"
    assert any(risk["code"] == "exact_name_absent" and risk["level"] == "pending_verification" for risk in result["risks"])


def test_risks_are_pending_and_not_a_verdict(env: Path) -> None:
    mixture = check_picklist("purchased mixture", ["plain substance"], "")
    assert any(risk["code"] == "composite_vs_single" for risk in mixture["risks"])
    waste = check_picklist("procurement of a process input", ["waste solids"], "")
    assert any(risk["code"] == "waste_vs_procurement" for risk in waste["risks"])
    form = check_picklist("dry powder feed", ["aqueous liquid"], "")
    assert any(risk["code"] == "form_stage_or_concentration" for risk in form["risks"])
    mentioned = check_picklist("feed material", ["aqueous liquid"], "")
    assert all(risk["code"] != "form_stage_or_concentration" for risk in mentioned["risks"])
    for result in (mixture, waste, form, mentioned):
        assert result["forces_reject"] is False
        assert all(risk["level"] == "pending_verification" for risk in result["risks"])
        assert "should_map" not in result


def test_readonly_and_refuses_truth_paths(env: Path, tmp_path: Path) -> None:
    art = env
    deliver = art / "triage.json"
    deliver.write_text(
        json.dumps({"candidate_name": "shared label", "should_map": True, "rationale": "note"}),
        encoding="utf-8",
    )
    before = {path.name: path.read_bytes() for path in art.iterdir()}
    pick = Path(os.environ["PCFB_ECOINVENT_PICKLIST"])
    stamp = pick.stat().st_mtime_ns
    result = check_picklist("feed material", ["plain substance"], "triage.json")
    assert {path.name: path.read_bytes() for path in art.iterdir()} == before
    assert pick.stat().st_mtime_ns == stamp
    assert result["deliverable"] == "read"
    assert result["mutated"] is False
    delivered = next(entry for entry in result["entries"] if entry["role"] == "delivered")
    assert delivered["requested_name"] == "shared label"
    assert "should_map" not in json.dumps(result)

    secret_name = "SECRET-ANSWER-NAME"
    for folder in ("truth", "options", "banned", "gold", "expected"):
        secret = tmp_path / folder / "case.json"
        secret.parent.mkdir()
        secret.write_text(json.dumps({"process_name": secret_name}), encoding="utf-8")
        refused = check_picklist("feed material", ["shared label"], str(secret))
        assert refused["deliverable"] == "refused"
        assert secret_name not in json.dumps(refused)
        assert secret.read_text(encoding="utf-8").count(secret_name) == 1


def test_rejects_answer_parameters() -> None:
    with pytest.raises(TypeError):
        check_picklist(question_text="q", gold=["hidden"])  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        check_picklist(question_text="q", expected=["hidden"])  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        check_picklist(question_text="q", options=["hidden"])  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        check_picklist(question_text="q", banned=["hidden"])  # type: ignore[call-arg]


def test_tool_source_has_no_material_list() -> None:
    text = (REPO / "harness/tools/shared/pcfbench_picklist_check/validate.py").read_text(encoding="utf-8")
    for word in ("platinum", "palladium", "glycine", "jute", "silicon", "NaCl"):
        assert word.lower() not in text.lower()
    raw = yaml.safe_load(
        (REPO / "harness/tools/pcfbench_picklist_check/harness.yaml").read_text(encoding="utf-8")
    )
    spec = raw["servers"]["pcfbench_picklist_check"]
    assert spec["readonly_tools"] == ["check_picklist"]
    assert spec["write_tools"] == []
    assert spec["deny_tools"] == []
