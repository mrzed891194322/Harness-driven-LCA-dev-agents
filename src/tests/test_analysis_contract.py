"""Domain checks on synthetic outputs. No installed database or model required."""

from copy import deepcopy
from pathlib import Path

import pytest

from backend.lca import output_evidence
from backend.lca.contracts import initial_draft
from backend.lca.control import Control
from backend.lca.definitions import load_schema, validate
from backend.lca.storage import Project
from harness.tools.shared.control_openlca.system_receipts import save

SCHEMAS = Path(__file__).resolve().parents[2] / "harness" / "schemas"
LCI = load_schema(SCHEMAS / "system_lci.json")
ANALYSIS = load_schema(SCHEMAS / "impact_analysis.json")
REF = "doc#p3"
META = {"source_ids": ["doc"]}


def value(q, unit="g", ref=REF):
    return dict(quantity=q, unit=unit, ref=ref)


def draft(schema, context, **fields):
    d = initial_draft(schema)
    d.update(
        context=context,
        coverage="complete",
        upstream=[REF],
        evidence=["原件第 3 页"],
        **fields,
    )
    return d


def inventory():
    d = draft(
        LCI,
        dict(target="一件制品", boundary="两个过程", purpose="inventory"),
        stage="lci",
        provenance="厂内模型第一版",
    )
    for pid, product, unit, scale in [("a", "成品", "件", 1), ("b", "蒸汽", "kg", 3)]:
        d["processes"].append(
            dict(
                id=pid,
                product=product,
                unit=unit,
                reference_quantity=1,
                ref=REF,
                scale=value(scale, "1"),
            )
        )
    out = dict(
        id="out",
        process="a",
        flow="成品",
        direction="output",
        kind="reference",
        state="known",
        reason="成品需求",
        **value(1, "件"),
    )
    link = dict(
        out,
        id="demand",
        kind="link",
        flow="蒸汽",
        quantity=3,
        unit="kg",
        direction="input",
        provider="b",
    )
    direct = dict(
        out,
        id="stack",
        process="b",
        flow="排放物",
        quantity=5,
        unit="g",
        kind="elementary",
        compartment="空气",
    )
    d["data"]["items"] = [
        out,
        link,
        direct,
        dict(
            out, id="internal", kind="internal", direction="internal", state="excluded"
        ),
    ]
    d["inventory"] = [
        dict(
            id="air",
            flow=direct["flow"],
            compartment=direct["compartment"],
            direction="output",
            total=value(15),
            parts=[dict(process="b", value=value(15))],
            source="scaled_exchanges",
        )
    ]
    return d


def comparison():
    return draft(
        ANALYSIS,
        dict(metric="烟气排放", baseline="每件成品", scope="both"),
        metric=dict(
            label="排放物", kind="elementary", method="空气输出", total=value(0)
        ),
        contributions=[
            dict(
                id=k,
                label=k,
                amount=value(q),
                share_pct=None,
                reason="排放和扣减分别列示",
            )
            for k, q in [("process", 8), ("credit", -8)]
        ],
        scenarios=[
            dict(
                id="heat",
                parameter="供热量",
                before=value(2, "MJ"),
                after=value(3, "MJ"),
                held_fixed="外购电不变",
                basis="reported",
                result=value(2),
                delta=value(2),
                relative_pct=None,
            )
        ],
    )


@pytest.mark.parametrize("builder,schema", [(inventory, LCI), (comparison, ANALYSIS)])
def test_scope_and_source_do_not_come_from_editable_claims(builder, schema):
    d = builder()
    assert not validate(d, schema, {**META, "plan_fields": d["context"]})
    assert (
        validate(d, schema, dict(plan_fields={"changed": "yes"}))[0]["code"] == "plan"
    )
    assert validate(d, schema, dict(source_ids=["other"]))[0]["path"] == "/upstream/0"
    assert validate(dict(d, gaps=["some"]), schema)
    assert validate(dict(d, coverage="no_data", gaps=["some"]), schema)
    assert validate(dict(d, type="foreground@5"), schema)


@pytest.mark.parametrize(
    "target,change",
    [
        ("link", {"provider": "missing"}),
        ("link", {"flow": "意外替换"}),
        ("link", {"unit": "t"}),
        ("link", {"quantity": 1}),
        ("direct", {"compartment": "水"}),
        ("direct", {"direction": "input"}),
        ("direct", {"quantity": 7}),
        ("direct", {"state": "unknown", "quantity": None}),
        ("part", {"process": "a"}),
        ("flow", {"total": value(8)}),
        ("flow", {"total": value(15, "kg")}),
        ("internal", {"state": "known"}),
        ("internal", {"id": "out"}),
    ],
)
def test_model_relations(target, change):
    d = inventory()
    rows = d["data"]["items"]
    flow = d["inventory"][0]
    objects = dict(
        link=rows[1], direct=rows[2], internal=rows[3], part=flow["parts"][0], flow=flow
    )
    objects[target].update(change)
    assert validate(d, LCI, META)


def test_assembly_preserves_alternatives_and_excludes_held():
    d = inventory()
    d.update(stage="assembly", inventory=[])
    d["context"]["purpose"] = "assembly"
    rows = d["data"]["items"]
    alt = dict(
        rows[1],
        id="dry_basis",
        kind="alternative",
        alternative_to="demand",
        state="excluded",
    )
    del alt["provider"]
    rows.append(alt)
    assert not validate(d, LCI, META)
    alt["alternative_to"] = alt["id"]
    assert validate(d, LCI, META)
    rows[-1] = dict(alt, kind="held", quantity=None, state="unknown")
    del rows[-1]["alternative_to"]
    assert validate(d, LCI, META)
    assert not validate(dict(d, coverage="partial", gaps=["湿基待确认"]), LCI, META)


def test_zero_negative_and_missing_divisors():
    d = comparison()
    assert not validate(d, ANALYSIS, META)
    d["scenarios"][0]["delta"]["quantity"] = 4
    assert validate(d, ANALYSIS, META)[0]["code"] == "change"
    d = comparison()
    d["contributions"][0]["amount"]["quantity"] = 7
    assert validate(d, ANALYSIS, META)[0]["code"] == "sum"
    d = comparison()
    d["scenarios"][0]["after"]["unit"] = "kWh"
    assert validate(d, ANALYSIS, META)[0]["code"] == "unit"
    d = comparison()
    d["contributions"][0].update(activity=value(4, "MJ"), factor=value(3, "g/MJ"))
    assert any(e["code"] == "factor" for e in validate(d, ANALYSIS, META))


def test_partial_has_quantity_and_no_invented_whole():
    d = comparison()
    del d["metric"]["total"]
    d.update(coverage="partial", gaps=["另一个过程未测"], scenarios=[])
    assert validate(d, ANALYSIS, META)
    d["metric"]["subtotal"] = value(0)
    assert not validate(d, ANALYSIS, META)
    d["contributions"][0]["share_pct"] = 0
    assert validate(d, ANALYSIS, META)
    d["contributions"] = []
    del d["metric"]["subtotal"]
    d["coverage"] = "no_data"
    assert not validate(d, ANALYSIS, META)


@pytest.fixture
def calculated(tmp_path):
    project = Project(tmp_path, "demo", workspace=True)
    folder = output_evidence.directory(project, "run")
    folder.mkdir(parents=True)
    target = dict(
        kind="inventory",
        target_id="air",
        direction="output",
        location_id=None,
        unit="g",
    )
    model = dict(
        product_system_id="unit-model", amount=1, unit="件", impact_method_id="m"
    )
    # Match the public solve_system payload while keeping the live IPC port closed.
    receipt = save(
        folder,
        dict(
            operation="solve_system",
            **model,
            inventory=[
                dict(
                    flow_id="air",
                    direction="output",
                    name="排放物",
                    unit="g",
                    compartment="空气",
                    location_id=None,
                    quantity=0,
                )
            ],
            impacts=[dict(impact_id="impact", name="影响", unit="points", quantity=-3)],
            contributions=[
                dict(**target, process_id=pid, name=pid, flow_id="product", quantity=q)
                for pid, q in [("process", 8), ("credit", -8)]
            ],
            parameter=dict(name="供热量", baseline=2, low=1, high=3),
            scenarios=[dict(**target, baseline=0, low=-2, high=2)],
        ),
    )
    key = receipt["system_receipt_id"]
    ref = key + "#inventory/0"

    def adopted(schema):
        spec = dict(
            schema=schema,
            metadata=META,
            run_id="run",
            key=schema["properties"]["id"]["const"],
            delivery={"by": "author"},
            agents={"author": {"controls": ["read", "validate"]}},
        )
        return Control(project, spec, "author", tmp_path)

    return dict(**model, system_receipt_id=key), ref, adopted


def test_solver_inventory_bound_to_current_run_and_indicator(calculated):
    solver, ref, api = calculated
    d = inventory()
    d.update(
        solver=solver, stage="lcia", processes=[], data={"items": []}, upstream=[ref]
    )
    d["context"]["purpose"] = "lcia"
    d["inventory"][0].update(
        source="openlca", flow_id="air", parts=[], total=value(0, "g", ref)
    )
    d["impacts"] = [
        dict(
            id="category",
            name="影响",
            method="方法 m",
            source="openlca",
            impact_id="impact",
            total=value(-3, "points", ref.replace("inventory", "impacts")),
        )
    ]
    control = api(LCI)
    records = {}
    assert not control.validate(d, mapping_export=records)
    assert set(records["systems"]) == {solver["system_receipt_id"]}
    for key, change in [
        ("impacts", {"impact_id": "other"}),
        ("inventory", {"location_id": "other"}),
        ("inventory", {"direction": "input"}),
        ("impacts", {"total": value(1, "points", ref)}),
    ]:
        invalid = deepcopy(d)
        invalid[key][0].update(change)
        assert control.validate(invalid)[0]["code"] == "system"
    assert control.validate(dict(d, solver=dict(solver, amount=2)))
    assert control.validate(
        dict(d, solver=dict(solver, system_receipt_id="system_" + "f" * 24))
    )
    del d["solver"]
    assert control.validate(d)


def test_solver_contributions_and_single_factor_variation(calculated):
    solver, ref, api = calculated
    d = comparison()
    d.update(solver=solver, upstream=[ref])
    d["metric"].update(target_id="air", direction="output", total=value(0, "g", ref))
    for i, c in enumerate(d["contributions"]):
        c.update(process_id=c["id"], flow_id="product")
        c["amount"]["ref"] = ref.split("#")[0] + f"#contributions/{i}"
    s = d["scenarios"][0]
    s.update(basis="openlca", variant="high")
    s["result"]["ref"] = ref.replace("inventory", "scenarios")
    control = api(ANALYSIS)
    assert not control.validate(d)
    s["variant"] = "low"
    assert control.validate(d)
    s["variant"] = "high"
    d["contributions"][0]["process_id"] = "credit"
    assert control.validate(d)


def test_notes_can_substantiate_an_analysis_only_when_provided(calculated):
    _, _, api = calculated
    control = api(ANALYSIS)
    d = comparison()
    d["upstream"] = ["notes#第三段"]
    d["metric"]["total"]["ref"] = d["upstream"][0]
    control.spec["metadata"] = {**META, "has_notes": True}
    assert not control.validate(d)
    control.spec["metadata"]["has_notes"] = False
    assert control.validate(d)
    assert validate(d, ANALYSIS, META)


def test_extreme_or_inconsistent_parameters():
    d = comparison()
    d["scenarios"].append(dict(d["scenarios"][0], id="higher", before=value(3, "MJ")))
    assert validate(d, ANALYSIS, META)[0]["code"] == "baseline"
    d = comparison()
    d["scenarios"][0]["before"]["quantity"] = float("nan")
    assert validate(d, ANALYSIS, META)[0]["code"] == "finite"


@pytest.mark.parametrize(
    "workflow,required",
    [
        ("system_lci", {"target": "测试成品", "boundary": "厂内", "purpose": "lcia"}),
        (
            "impact_analysis",
            {"metric": "指定指标", "baseline": "一批", "scope": "both"},
        ),
    ],
)
def test_panel_empty_optional_values_and_evidence_gaps(tmp_path, workflow, required):
    """Exercise the actual panel payload through preview, run and delivery."""
    import shutil

    from tests.test_lca_workflow import URL, client, execute

    shutil.copytree(
        SCHEMAS.parent,
        tmp_path / "harness",
        ignore=shutil.ignore_patterns("__pycache__"),
    )

    def driver(name, prompt, call):
        d = call("read")["data"]
        assert d["context"] == fields
        assert d["id"] == workflow
        assert all(not d["context"][key] for key in fields.keys() - required.keys())
        patch = dict(
            coverage="no_data",
            upstream=["notes#首段"],
            gaps=["无数量或可用模型"],
            evidence=["计划只给出系统边界"],
        )
        if workflow == "system_lci":
            patch.update(provenance="研究说明")
        assert call("edit", path="", fields=patch)["ok"]
        result = call("validate")
        assert result["valid"], result
        assert call("deliver")["accepted"]

    with client(tmp_path, driver) as api:
        catalog = api.get("/api/lca/catalog").json()
        plan = next(w for w in catalog["workflows"] if w["id"] == workflow)
        fields = {f["id"]: required.get(f["id"], "") for f in plan["fields"]}
        assert all(not f["required"] or fields[f["id"]] for f in plan["fields"])
        request = dict(
            workflow=workflow,
            mode="new",
            notes="仅讨论厂内范围。",
            source_ids=[],
            fields=fields,
        )
        preview = api.post(URL + "/preview", json=request).json()["nodes"][0]
        for name, actor in preview["agents"].items():
            assert "notes#" in actor["prompt"]
            assert ("control_openlca.solve_system" in actor["tools"]) == (
                name == preview["delivery"]["by"]
            )
            assert "control_openlca.create_system" not in actor["tools"]
        state = execute(api, request)
        assert state["status"] == "committed", state
        doc = Project(tmp_path, "case").version(workflow, "v1")
        assert doc["coverage"] == "no_data" and doc["context"] == fields
