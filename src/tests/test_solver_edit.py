"""Exercise receipt adoption through the same role-scoped control used by Pi."""

from copy import deepcopy
from pathlib import Path

import pytest

from backend.lca import calculations, output_evidence
from backend.lca.contracts import initial_draft
from backend.lca.control import Control
from backend.lca.definitions import load_schema
from backend.lca.storage import Project, atomic_json
from harness.tools.shared.control_openlca.system_receipts import save

SCHEMAS = Path(__file__).resolve().parents[2] / "harness" / "schemas"
FLOW = dict(flow_id="water", direction="output", location_id=None)
IMPACT = dict(impact_id="tox")


def _record():
    # Same flow and direction at two locations, and one baseline beyond the preview.
    flow = dict(name="水", unit="L", compartment="水体", **FLOW)
    a = dict(
        kind="inventory",
        target_id="water",
        direction="output",
        location_id=None,
        unit="L",
    )
    b = dict(
        kind="impact", target_id="tox", direction=None, location_id=None, unit="points"
    )
    return dict(
        operation="solve_system",
        resource_released=True,
        product_system_id="recycling",
        amount=4,
        unit="kg",
        impact_method_id="m",
        impact_method_name="方法 m",
        inventory=[
            dict(flow, location_id="river", quantity=8),
            dict(flow, direction="input", quantity=20),
            dict(flow, flow_id="salt", name="盐", unit="g", quantity=1),
            dict(flow, quantity=0),
        ],
        impacts=[
            dict(impact_id="other", name="另一指标", quantity=0, unit="m3"),
            dict(name="毒性", quantity=-4, unit="points", **IMPACT),
        ],
        contributions=[
            dict(**target, process_id=pid, name=pid, flow_id="product", quantity=q)
            for target, pid, q in [
                (a, "release", 2),
                (a, "uptake", -2),
                (b, "credit", -5),
                (b, "plant", 1),
            ]
        ],
        contribution_checks=[
            dict(a, count=2, quantity=0),
            dict(b, count=2, quantity=-4),
        ],
        parameter=dict(name="heat", baseline=8, low=6, high=10, context_id="boiler"),
        scenarios=[
            dict(a, baseline=0, low=-1, high=1),
            dict(b, baseline=-4, low=-6, high=-2),
        ],
    )


def _setup(tmp_path, mode="both", record=None):
    system = mode in ("inventory", "lcia", "assembly")
    key = "system_lci" if system else "impact_analysis"
    plan = (
        dict(target="4 kg", boundary="厂界", purpose=mode)
        if system
        else dict(metric="指定指标", baseline="4 kg", scope=mode)
    )
    project = Project(tmp_path, "demo", workspace=True)
    atomic_json(
        project._file(".run.json"),
        dict(run_id="trial", output=key, revision=0, version="v1"),
    )
    folder = output_evidence.directory(project, "trial")
    folder.mkdir(parents=True)
    rid = save(folder, record or _record())["system_receipt_id"]
    role = dict(
        controls=["read", "edit", "read_source", "read_receipt", "validate", "deliver"],
        tools=["control_openlca.read_system_result", "calculation.evaluate"],
    )
    spec = dict(
        schema=load_schema(SCHEMAS / (key + ".json")),
        metadata=dict(source_ids=["doc"], plan_fields=plan),
        sources=[{"id": "doc"}],
        run_id="trial",
        owner="trial--0",
        key=key,
        checkpoint=False,
        delivery=dict(by="writer"),
        agents=dict(writer=role),
    )
    draft = initial_draft(spec["schema"])
    draft["context"] = plan
    payload = dict(
        system_receipt_id=rid,
        upstream=["S1#p2"],
        evidence=["已核对模型"],
        coverage="complete",
        targets=[IMPACT],
    )
    if system:
        draft["processes"] = [
            dict(
                id="line",
                product="回收料",
                unit="kg",
                reference_quantity=4,
                ref="doc#p1",
            )
        ]
        draft["data"]["items"] = [
            dict(
                id="ref",
                process="line",
                flow="回收料",
                direction="output",
                kind="reference",
                quantity=4,
                unit="kg",
                state="known",
                reason="基准",
                ref="doc#p1",
            )
        ]
        payload.update(
            provenance="现有回收模型",
            targets=[FLOW, IMPACT] if mode == "lcia" else [FLOW],
        )
    else:
        payload.update(conclusions=["可比较"], limitations=["仅限厂界"])
        if mode != "contribution":
            payload.update(parameter_unit="MJ", held_fixed="其余用量固定")
    project.start(key, spec["owner"], draft)
    control = Control(project, spec, "writer", tmp_path)
    _ok(control, "read")
    return control, payload


def _ok(control, name, **args):
    result = control.call(name, **args)
    assert result["ok"], result
    return result


def _adopt(control, payload):
    previous = control.revision
    result = _ok(control, "edit", system_result=payload)
    assert result["revision"] == control.revision == previous + 1
    assert _ok(control, "validate")["valid"]
    return control.project.read(control.spec["key"])["data"]


@pytest.mark.parametrize("purpose", ["lcia", "inventory"])
def test_system_keeps_plan_model_and_original_indices(tmp_path, purpose):
    record = _record()
    if purpose == "inventory":
        record.update(
            impacts=[],
            impact_method_id=None,
            impact_method_name=None,
            contributions=[],
            contribution_checks=[],
            scenarios=[],
            parameter=None,
        )
    ctl, payload = _setup(tmp_path, purpose, record)
    before = _ok(ctl, "read")["data"]
    doc = _adopt(ctl, payload)
    for key in ("context", "data", "processes"):
        assert doc[key] == before[key]
    assert doc["upstream"] == ["doc#p2"]
    assert doc["inventory"][0]["total"]["ref"].endswith("#/inventory/3")
    if purpose == "lcia":
        assert doc["impacts"][0]["total"]["ref"].endswith("#/impacts/1")
        assert doc["impacts"][0]["method"] == "方法 m"
    else:
        assert doc["stage"] == "lci" and not doc["impacts"]
    assert list(_ok(ctl, "deliver")["receipt"]["systems"]) == [
        payload["system_receipt_id"]
    ]


@pytest.mark.parametrize(
    "scope, count", [("both", 6), ("contribution", 2), ("sensitivity", 4)]
)
def test_signed_calculations_and_only_requested_scope(tmp_path, scope, count):
    ctl, payload = _setup(tmp_path, scope)
    doc = _adopt(ctl, payload)
    metric = doc["metric"]
    assert metric["total"]["quantity"] == -4 and metric["total"]["ref"].endswith(
        "#/impacts/1"
    )
    if scope == "sensitivity":
        assert not doc["contributions"]
    else:
        assert [r["share_pct"] for r in doc["contributions"]] == [125, -25]
        first = doc["contributions"][0]
        assert first["amount"]["ref"].endswith("#/contributions/2")
        assert first["share_calculation"]["inputs"][0]["ref"] == first["amount"]["ref"]
    if scope == "contribution":
        assert not doc["scenarios"]
    else:
        low, high = doc["scenarios"]
        assert low["result"]["ref"].endswith("#/scenarios/1/low")
        assert high["after"]["ref"].endswith("#/parameter/high")
        assert [s["delta"]["quantity"] for s in (low, high)] == [-2, 2]
        assert [s["relative_pct"] for s in (low, high)] == [50, -50]
    receipt = _ok(ctl, "deliver")["receipt"]
    assert len(receipt["calculations"]) == count
    assert list(receipt["systems"]) == [payload["system_receipt_id"]]


def test_zero_baseline_and_stale_or_implicit_replacement(tmp_path):
    ctl, payload = _setup(tmp_path)
    prior = Control(ctl.project, ctl.spec, "writer", tmp_path)
    _ok(prior, "read")
    doc = _adopt(ctl, dict(payload, targets=[FLOW]))
    assert doc["metric"]["kind"] == "elementary"
    assert all(
        r["share_pct"] is None and "share_calculation" not in r
        for r in doc["contributions"]
    )
    assert all(
        r["relative_pct"] is None and "relative_calculation" not in r
        for r in doc["scenarios"]
    )
    assert not ctl.call("edit", system_result=payload)["ok"]
    assert not prior.call("edit", system_result=dict(payload, replace=True))["ok"]
    assert len(list(calculations.directory(ctl.project, "trial").glob("*.json"))) == 2
    replacement = _adopt(ctl, dict(payload, replace=True))
    assert replacement["metric"]["kind"] == "impact"
    assert len(_ok(ctl, "deliver")["receipt"]["calculations"]) == 6


def test_partial_analysis_does_not_manufacture_scenarios(tmp_path):
    record = dict(_record(), parameter=None, scenarios=[])
    ctl, payload = _setup(tmp_path, record=record)
    del payload["parameter_unit"], payload["held_fixed"]
    assert not ctl.call("edit", system_result=payload)["ok"]
    assert not ctl.call("edit", system_result=dict(payload, coverage="partial"))["ok"]
    doc = _adopt(ctl, dict(payload, coverage="partial", gaps=["未核实可变参数"]))
    assert not doc["scenarios"] and len(doc["contributions"]) == 2


@pytest.mark.parametrize(
    "grant",
    [
        "edit",
        "read",
        "read_receipt",
        "read_source",
        "calculation.evaluate",
        "control_openlca.read_system_result",
    ],
)
def test_permissions_bind_both_discovery_and_execution(tmp_path, grant):
    ctl, payload = _setup(tmp_path)
    spec = deepcopy(ctl.spec)
    spec["agents"]["writer"]["tools" if "." in grant else "controls"].remove(grant)
    restricted = Control(ctl.project, spec, "writer", tmp_path)
    assert "system_result" not in restricted.tools.get("edit", {}).get(
        "inputSchema", {}
    ).get("properties", {})
    assert restricted.call("edit", system_result=payload) == Control.denied()


def test_wrong_run_create_ambiguity_and_unsupported_overrides_are_atomic(tmp_path):
    ctl, payload = _setup(tmp_path)
    foreign = output_evidence.directory(ctl.project, "other")
    foreign.mkdir(parents=True)
    other = save(foreign, _record())
    created = save(
        output_evidence.directory(ctl.project, "trial"), dict(operation="create_system")
    )
    for change in (
        dict(system_receipt_id=other["system_receipt_id"]),
        dict(system_receipt_id=created["system_receipt_id"]),
        dict(upstream=["not-bound#p2"]),
        dict(quantity=1),
        dict(targets=[FLOW, IMPACT]),
        dict(targets=[dict(flow_id="water", direction="output")]),
        dict(targets=[dict(FLOW, location_id="river")]),
        dict(targets=[dict(impact_id="other")]),
        dict(targets=[dict(IMPACT, direction="input")]),
        dict(targets=[dict(FLOW, quantity=0)]),
        dict(targets=[dict(impact_id="missing")]),
    ):
        assert not ctl.call("edit", system_result=dict(payload, **change))["ok"], change
    assert not calculations.directory(ctl.project, "trial").exists()
    assert ctl.project.read(ctl.spec["key"])["revision"] == ctl.revision


@pytest.mark.parametrize("kind", ["inventory", "impact"])
def test_single_solved_target_needs_no_copied_ids_or_result_refs(tmp_path, kind):
    record = _record()
    for key in ("contributions", "scenarios", "contribution_checks"):
        record[key] = [row for row in record[key] if row["kind"] == kind]
    ctl, request = _setup(tmp_path, record=record)
    del request["targets"], request["evidence"]
    doc = _adopt(ctl, request)
    # The flow is past the preview and other locations of the same flow exist.
    flow = kind == "inventory"
    target = "inventory/3" if flow else "impacts/1"
    ref = request["system_receipt_id"] + "#/" + target
    assert doc["metric"]["total"]["ref"] == ref
    assert doc["evidence"] == [ref] and doc["upstream"] == ["doc#p2"]
    assert doc["metric"]["target_id"] == ("water" if flow else "tox")
    assert [r["share_pct"] for r in doc["contributions"]] == (
        [None, None] if flow else [125, -25]
    )
    assert [r["after"]["quantity"] for r in doc["scenarios"]] == [6, 10]
    _ok(ctl, "deliver")


@pytest.mark.parametrize(
    "condition", ["many", "none", "wrong_unit", "missing", "system"]
)
def test_implicit_target_is_unambiguous_and_analysis_only(tmp_path, condition):
    record = _record()
    checks = record["contribution_checks"]
    if condition == "none":
        checks.clear()
    elif condition in ("wrong_unit", "missing"):
        checks.pop()
        checks[0]["unit" if condition == "wrong_unit" else "target_id"] = "other"
    mode = "lcia" if condition == "system" else "contribution"
    ctl, request = _setup(tmp_path, mode=mode, record=record)
    del request["targets"]
    draft = ctl.project.read(ctl.spec["key"])
    result = ctl.call("edit", system_result=request)
    assert not result["ok"]
    if condition in ("many", "system"):
        assert "targets" in result["error"]
    if condition == "none":
        assert "flow_ids" in result["error"]
    assert ctl.project.read(ctl.spec["key"]) == draft
    assert not calculations.directory(ctl.project, "trial").exists()
