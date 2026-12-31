"""Through the real editor, run-local calculator, evidence collector and delivery."""

import hashlib
from copy import deepcopy
from pathlib import Path

import pytest

from backend.lca import calculations
from backend.lca.contracts import initial_draft
from backend.lca.control import Control
from backend.lca.definitions import load_schema
from backend.lca.storage import Project, atomic_json, load_json

SCHEMAS = Path(__file__).resolve().parents[2] / "harness" / "schemas"
KEY = "impact_analysis"


def editor(
    tmp_path, *, scope="both", notes=True, omit=None, contract=KEY, workspace=False
):
    schema = load_schema(SCHEMAS / f"{contract}.json")
    project = Project(tmp_path, "case", workspace=workspace)
    if workspace:
        atomic_json(
            project._file(".run.json"),
            dict(run_id="run", output=KEY, revision=0, version="v1"),
        )
    plan = dict(metric="淡水消耗", baseline="一台", scope=scope)
    doc = initial_draft(schema)
    doc["context"] = plan
    project.start(KEY, "run--0", doc)
    grants = ["read", "read_source", "read_receipt", "edit", "validate", "deliver"]
    role = {
        "controls": [v for v in grants if v != omit],
        "tools": [] if omit == "evaluate" else ["calculation.evaluate"],
    }
    spec = dict(
        schema=schema,
        metadata=dict(source_ids=["log", "table"], plan_fields=plan, has_notes=notes),
        sources=[{"id": "log"}, {"id": "table"}],
        key=KEY,
        run_id="run",
        owner="run--0",
        checkpoint=False,
        agents={"writer": role},
        delivery={"by": "writer"},
    )
    return Control(project, spec, "writer", tmp_path)


def example():
    return {
        "unit": "L/台",
        "method": "实测用量乘耗水系数",
        "items": [
            dict(
                id="A + 2",
                label="铜",
                activity=4,
                unit="kg",
                activity_ref="S1#2",
                factor=3,
                factor_unit="L/kg",
                factor_ref="S2#2",
            ),
            dict(
                id="再生料",
                activity=2,
                unit="kg",
                activity_ref="log#3",
                factor=-1,
                factor_unit="L/kg",
                factor_ref="table#3",
            ),
        ],
        "excluded": [],
        "scenarios": [
            dict(
                id="low",
                changed_id="A + 2",
                changed_field="factor",
                change_pct=-10,
                ref="notes#1",
            ),
            dict(
                id="high",
                changed_id="A + 2",
                changed_field="factor",
                change_pct=10,
                ref="notes#1",
            ),
            dict(
                id="recovery",
                changed_id="再生料",
                changed_field="activity",
                after=3,
                ref="log#4",
            ),
        ],
    }


def write(ctrl, data):
    assert ctrl.call("read")["ok"]
    receipt = ctrl.call("edit", factor_analysis=data)
    assert receipt["ok"], receipt
    assert ctrl.call("validate")["valid"]
    return ctrl.project.read(KEY)["data"]


@pytest.mark.parametrize("partial", [True, False])
def test_factor_estimate_independent_scenarios_and_archived_receipts(tmp_path, partial):
    ctrl = editor(tmp_path)
    data = example()
    if partial:
        data["excluded"].append(dict(id="蒸汽", ref="S2#5", reason="指定来源未列因子"))
    original = deepcopy(data)
    doc = write(ctrl, data)
    assert data == original
    assert not ctrl.project.receipt("run--0")
    assert doc["context"] == ctrl.spec["metadata"]["plan_fields"]
    assert doc["coverage"] == ("partial" if partial else "complete")
    metric = doc["metric"]
    base = metric["subtotal" if partial else "total"]
    assert (base["quantity"], base["unit"]) == (10, "L/台")
    a, b = doc["contributions"]
    assert (a["activity"]["ref"], a["factor"]["ref"]) == ("log#2", "table#2")
    assert [s["before"]["quantity"] for s in doc["scenarios"]] == [3, 3, 2]
    assert [s["after"]["quantity"] for s in doc["scenarios"]] == [2.7, 3.3, 3]
    assert [s["result"]["quantity"] for s in doc["scenarios"]] == [8.8, 11.2, 9]
    assert [s["delta"]["quantity"] for s in doc["scenarios"]] == [-1.2, 1.2, -1]
    if partial:
        assert "total" not in metric and "table#5" in doc["gaps"][0]
        assert metric["subtotal_scope"] == {
            "included": ["A + 2", "再生料"],
            "excluded": ["蒸汽"],
        }
        assert all(
            v["share_pct"] is None and "share_calculation" not in v for v in (a, b)
        )
        assert all(
            s["scope"] == "subtotal"
            and s["relative_pct"] is None
            and "relative_calculation" not in s
            for s in doc["scenarios"]
        )
    else:
        assert (a["share_pct"], b["share_pct"]) == (120, -20)
        assert [s["relative_pct"] for s in doc["scenarios"]] == [-12, 12, -10]
    record = ctrl.call("read", calculation_id=base["calculation"]["calculation_id"])[
        "calculation"
    ]
    assert (
        record["inputs"][0]["calculation_id"]
        == a["amount"]["calculation"]["calculation_id"]
    )
    assert ctrl.call("deliver")["accepted"]
    assert ctrl.project.version(KEY, "v1") == doc
    manifest = load_json(ctrl.project.path / "history" / KEY / "v1" / "manifest.json")
    used = manifest["calculations"]
    assert used[record["calculation_id"]] == record
    assert set(used) == {
        p.stem for p in calculations.directory(ctrl.project, "run").glob("*.json")
    }


def test_zero_denominator_keeps_absolute_results(tmp_path):
    data = example()
    data["items"][1]["activity"] = 12
    doc = write(editor(tmp_path), data)
    assert doc["metric"]["total"]["quantity"] == 0
    assert doc["scenarios"][0]["delta"]["quantity"] == -1.2
    assert all(s["relative_pct"] is None for s in doc["scenarios"])
    assert all(c["share_pct"] is None for c in doc["contributions"])


@pytest.mark.parametrize("scope", ["both", "contribution"])
def test_no_scenarios_completeness_follows_plan(tmp_path, scope):
    data = example()
    del data["scenarios"]
    data["limitations"] = ["限定厂区"]
    data["items"] = [dict(data["items"][0], id=f"item {n}") for n in range(34)]
    doc = write(editor(tmp_path, scope=scope), data)
    assert doc["metric"]["total"]["quantity"] == 408
    assert doc["coverage"] == ("partial" if scope == "both" else "complete")
    assert doc["limitations"] == ["限定厂区"]
    assert bool(doc["gaps"]) == (scope == "both")


@pytest.mark.parametrize(
    "omit", ["read", "read_source", "read_receipt", "edit", "evaluate", "contract"]
)
def test_factor_edit_requires_each_grant_and_frozen_contract(tmp_path, omit):
    ctrl = editor(
        tmp_path, omit=omit, contract="system_lci" if omit == "contract" else KEY
    )
    if "edit" in ctrl.tools:
        assert "factor_analysis" not in ctrl.tools["edit"]["inputSchema"]["properties"]
    assert ctrl.call("edit", factor_analysis=example()) == ctrl.denied()


@pytest.mark.parametrize(
    "case",
    [
        "unknown_source",
        "missing_notes",
        "missing_position",
        "duplicate",
        "duplicate_scenario",
        "excluded_change",
        "overlap",
        "both_changes",
        "neither_change",
        "extra_field",
        "fake_receipt",
        "missing_excluded",
        "mixed_edit",
        "mismatched_scale",
        "mismatched_impact",
        "mismatched_basis",
    ],
)
def test_invalid_estimates_leave_draft_and_calculator_untouched(tmp_path, case):
    ctrl = editor(tmp_path, notes=case != "missing_notes")
    initial = ctrl.project.read(KEY)
    assert ctrl.call("read")["ok"]
    data = example()
    first = data["items"][0]
    s = data["scenarios"][0]
    if case == "unknown_source":
        first["factor_ref"] = "S3#2"
    elif case == "missing_position":
        first["activity_ref"] = "S1"
    elif case == "duplicate":
        data["items"].append(first.copy())
    elif case == "duplicate_scenario":
        data["scenarios"].append(s.copy())
    elif case in ("excluded_change", "overlap"):
        ref = "B" if case == "excluded_change" else first["id"]
        data["excluded"] = [dict(id=ref, ref="S2#5", reason="未核实")]
        s["changed_id"] = ref
    elif case == "both_changes":
        s["after"] = 1
    elif case == "neither_change":
        del s["change_pct"]
    elif case == "extra_field":
        data["context"] = {}
    elif case == "fake_receipt":
        first["calculation_id"] = "calc_" + "a" * 24
    elif case == "missing_excluded":
        del data["excluded"]
    elif case == "mismatched_scale":
        first["factor_unit"] = "L/t"
    elif case == "mismatched_impact":
        first["factor_unit"] = "m³/kg"
    elif case == "mismatched_basis":
        first["unit"] = "kg/批"
    extra = {"changes": []} if case == "mixed_edit" else {}
    assert not ctrl.call("edit", factor_analysis=data, **extra)["ok"]
    assert ctrl.project.read(KEY) == initial
    assert not calculations.directory(ctrl.project, "run").exists()


def test_explicit_replace_is_revision_bound_and_keeps_plan(tmp_path):
    ctrl = editor(tmp_path)
    data = example()
    assert not ctrl.call("edit", factor_analysis=data)["ok"]
    doc = write(ctrl, data)
    result = ctrl.call("edit", factor_analysis=data)
    assert not result["ok"] and "replace" in result["error"]
    assert ctrl.project.read(KEY)["data"] == doc
    saved = ctrl.revision
    ctrl.project.edit(
        KEY,
        "run--0",
        saved,
        [{"op": "replace", "path": "/conclusions", "value": ["已复核"]}],
    )
    data["replace"] = True
    assert not ctrl.call("edit", factor_analysis=data)["ok"]
    assert write(ctrl, data)["context"] == doc["context"]
    assert ctrl.revision == saved + 2


@pytest.mark.parametrize("override", ["/context/metric", "/type", "/solver"])
def test_replace_protects_frozen_plan_and_solver(tmp_path, override):
    ctrl = editor(tmp_path)
    assert ctrl.call("read")["ok"]
    assert ctrl.call(
        "edit", changes=[{"op": "add", "path": override, "value": "changed"}]
    )["ok"]
    before = ctrl.project.read(KEY)
    assert not ctrl.call("edit", factor_analysis=dict(example(), replace=True))["ok"]
    assert ctrl.project.read(KEY) == before
    assert not calculations.directory(ctrl.project, "run").exists()


def test_one_activity_with_explicit_basis_and_plan_gap(tmp_path):
    data = example()
    data["items"] = [dict(data["items"][0], unit="kg/台", factor_unit="L / (kg)")]
    data["scenarios"] = data["scenarios"][:2]
    data["gaps"] = ["回收方案资料未提供"]
    doc = write(editor(tmp_path), data)
    assert doc["coverage"] == "partial"
    assert doc["metric"]["total"]["quantity"] == 12
    assert doc["contributions"][0]["share_pct"] == 100
    assert doc["scenarios"][0]["relative_pct"] == -10
    assert doc["gaps"] == data["gaps"]


def test_tampered_calculation_blocks_delivery(tmp_path):
    ctrl = editor(tmp_path)
    doc = write(ctrl, example())
    key = doc["scenarios"][0]["after"]["calculation"]["calculation_id"]
    (calculations.directory(ctrl.project, "run") / f"{key}.json").unlink()
    assert not ctrl.call("validate")["valid"]
    assert not ctrl.call("deliver")["accepted"]
    assert ctrl.project.read(KEY)["data"] == doc


def test_receipt_fraction_mismatch_blocks_delivery(tmp_path):
    import json

    ctrl = editor(tmp_path)
    doc = write(ctrl, example())
    key = doc["contributions"][0]["amount"]["calculation"]["calculation_id"]
    path = calculations.directory(ctrl.project, "run") / (key + ".json")
    data = json.loads(path.read_bytes())
    data["exact"] = "99/10"
    path.write_text(json.dumps(data), encoding="utf8")
    assert not ctrl.call("validate")["valid"]
    assert not ctrl.call("deliver")["accepted"]


def test_partial_ref_gives_explicit_missing_ref_guidance_and_replace_hint(tmp_path):
    ctrl = editor(tmp_path)
    assert ctrl.call("read")["ok"]
    partial = example()
    del partial["items"][0]["activity_ref"]
    reply = ctrl.call("edit", factor_analysis=partial)
    assert not reply["ok"]
    assert "参数不符合工具定义" not in reply["error"]
    assert "同一出处" in reply["error"] and "activity_ref" in reply["error"]
    assert "factor_ref" in reply["error"]
    missing = example()
    del missing["items"][0]["activity_ref"]
    del missing["items"][0]["factor_ref"]
    blank = ctrl.call("edit", factor_analysis=missing)
    assert not blank["ok"]
    assert "同一出处" in blank["error"] and "ref" in blank["error"]
    data = example()
    write(ctrl, data)
    again = ctrl.call("edit", factor_analysis=data)
    assert not again["ok"]
    assert "factor_analysis" in again["error"] and "replace=true" in again["error"]


def test_short_form_parameter_error_identifies_missing_field(tmp_path):
    ctrl = editor(tmp_path)
    assert ctrl.call("read")["ok"]
    request = example()
    del request["items"][0]["factor_ref"]
    result = ctrl.call("edit", factor_analysis=request)
    assert not result["ok"]
    assert "factor_ref" in result["error"] and "items[0]" in result["error"]
    assert "参数不符合工具定义" not in result["error"]


def _cited_estimate(tmp_path):
    ctrl = editor(tmp_path, workspace=True)
    text = (
        "W37 再生水 36 L，系数 7 kg CO2e/L\n"
        "试算活动量减少 12%\n备选因子 2.8 kg CO2e/L\n替代增幅 +12%\n"
    ).encode()
    path = ctrl.project._file("sources/log/raw")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text)
    ctrl.spec["metadata"]["sources"] = [
        {"id": "log", "name": "plant.txt", "sha256": hashlib.sha256(text).hexdigest()}
    ]
    return ctrl, dict(
        method="直接因子",
        unit="kg CO2e",
        items=[
            dict(
                id="W37",
                label="再生水",
                activity=36,
                unit="L",
                factor=7,
                factor_unit="kg CO2e/L",
                ref="S1#L1",
            )
        ],
        excluded=[],
        scenarios=[
            dict(
                id="a",
                changed_id="W37",
                changed_field="activity",
                change_pct=-12,
                ref="S1#L2",
            ),
            dict(
                id="b", changed_id="W37", changed_field="factor", after=2.8, ref="S1#L3"
            ),
        ],
    )


def test_compact_same_source_preserves_identity_and_independent_references(tmp_path):
    ctrl, request = _cited_estimate(tmp_path)
    doc = write(ctrl, request)
    (item,) = doc["contributions"]
    assert (item["id"], item["label"]) == ("W37", "再生水")
    assert item["activity"]["ref"] == item["factor"]["ref"] == "log#L1"
    assert doc["upstream"] == ["log#L1", "log#L2", "log#L3"]
    activity, factor = doc["scenarios"]
    assert activity["before"]["ref"] == factor["before"]["ref"] == "log#L1"
    assert activity["after"]["ref"] == "log#L2"
    assert factor["after"]["ref"] == "log#L3"
    assert activity["after"]["quantity"] == 31.68
    assert ctrl.call("deliver")["accepted"]


@pytest.mark.parametrize(
    "case", ["mixed", "stale_factor", "percent", "opposite", "after"]
)
def test_bad_factor_or_perturbation_evidence_stops_before_calculation(tmp_path, case):
    ctrl, request = _cited_estimate(tmp_path)
    item = request["items"][0]
    change, substitution = request["scenarios"]
    if case == "mixed":
        item["factor_ref"] = "S1#L1"
    elif case == "stale_factor":
        # Neither a decimal prefix nor a digit embedded in the unit is a reading.
        item.update(activity_ref=item.pop("ref"), factor_ref="S1#L3", factor=2)
    elif case == "percent":
        change.update(ref="S1#L1", change_pct=36)
    elif case == "opposite":
        change["ref"] = "S1#L4"
    elif case == "after":
        substitution["ref"] = "S1#L1"
    initial = ctrl.project.read(KEY)
    assert ctrl.call("read")["ok"]
    reply = ctrl.call("edit", factor_analysis=request)
    assert not reply["ok"], reply
    if case == "mixed":
        assert "items[0]" in reply["error"]
    else:
        expected = "items[0].factor_ref" if case == "stale_factor" else "scenarios["
        assert reply["errors"][0]["path"].startswith(expected)
    assert ctrl.project.read(KEY) == initial
    assert not calculations.directory(ctrl.project, "run").exists()
