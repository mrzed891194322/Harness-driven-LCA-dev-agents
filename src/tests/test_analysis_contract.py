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

    plan_id = workflow
    if workflow == "system_lci":
        # Older personal templates keep working without advertising two extra
        # built-in tasks. Exercise the template through the same panel API.
        import json

        from backend.lca.definitions import Catalog

        plan_id = "personal-lci"
        template = Catalog(tmp_path).plans[workflow].model_dump()
        path = tmp_path / ".local/harness/workflows" / f"{plan_id}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**template, "id": plan_id}), encoding="utf8")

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
        plan = next(w for w in catalog["workflows"] if w["id"] == plan_id)
        assert plan["nodes"] == [workflow]
        assert workflow in {n["id"] for n in catalog["nodes"]}
        assert workflow in catalog["schemas"]
        fields = {f["id"]: required.get(f["id"], "") for f in plan["fields"]}
        assert all(not f["required"] or fields[f["id"]] for f in plan["fields"])
        request = dict(
            workflow=plan_id,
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


def _editor(tmp_path, schema):
    project = Project(tmp_path, "model")
    key = schema["properties"]["id"]["const"]
    project.start(key, "run--0", initial_draft(schema))
    spec = dict(
        schema=schema,
        metadata=META,
        key=key,
        run_id="run",
        owner="run--0",
        checkpoint=False,
        agents={"author": {"controls": ["read", "edit", "validate", "deliver"]}},
        delivery={"by": "author"},
    )
    ctrl = Control(project, spec, "author", tmp_path)
    assert ctrl.call("read")["ok"]
    return ctrl


def _assembly():
    d = inventory()
    d.update(stage="assembly", inventory=[])
    d["context"]["purpose"] = "assembly"
    return d


@pytest.mark.parametrize("partial", [True, False])
def test_known_demand_is_checked_even_when_other_data_missing(tmp_path, partial):
    c = _editor(tmp_path, LCI)
    d = _assembly()
    if partial:
        d.update(coverage="partial", gaps=["另购材料缺失"])
        d["data"]["items"].append(
            dict(
                d["data"]["items"][0],
                id="additional",
                flow="另购材料",
                kind="held",
                state="unknown",
                direction="input",
                quantity=None,
            )
        )
    d["processes"][1]["scale"] = value(4, "1")
    assert c.call("edit", changes=[dict(op="replace", path="", value=d)])["ok"]
    assert c.call("validate")["errors"][0]["code"] == "balance"
    assert not c.call("deliver")["accepted"]
    assert not c.project.history("system_lci")
    assert c.call("read")["data"] == d
    assert c.call("edit", path="/processes/1/scale", fields={"quantity": 3})["ok"]
    assert c.call("validate")["valid"]
    assert c.call("deliver")["accepted"]


def test_unknown_demand_only_defers_the_affected_balance():
    d = _assembly()
    d.update(coverage="partial", gaps=["另一过程的蒸汽用量缺失"])
    rows = d["data"]["items"]
    rows[1].update(state="unknown", quantity=None)
    assert not validate(d, LCI, META)
    d["processes"][0]["scale"]["quantity"] = 2
    assert validate(d, LCI, META)[0]["code"] == "balance"
    d["processes"][0]["scale"]["quantity"] = 1
    rows.pop(0)
    assert validate(d, LCI, META)[0]["code"] == "reference"
    d["stage"] = "unresolved"
    assert not validate(d, LCI, META)


def test_missing_unrelated_multiplier_cannot_disable_known_balance():
    d = _assembly()
    d.update(coverage="partial", gaps=["一项待查"])
    d["processes"].append(
        dict(id="c", product="另购材料", unit="kg", reference_quantity=1, ref=REF)
    )
    assert not validate(d, LCI, META)
    d["processes"][1]["scale"]["quantity"] = 4
    assert validate(d, LCI, META)[0]["code"] == "balance"


def test_partial_cannot_mask_invalid_totals_or_unsupported_claims():
    d = comparison()
    d.update(coverage="partial", gaps=["无其他过程分解"], scenarios=[])
    d["contributions"].pop()
    assert validate(d, ANALYSIS, META)[0]["code"] == "sum"
    d["metric"]["unallocated"] = value(-8)
    assert not validate(d, ANALYSIS, META)
    for invalid in (value(8), value(-8, "kg")):
        d["metric"]["unallocated"] = invalid
        assert validate(d, ANALYSIS, META)
    d["metric"]["unallocated"] = value(-8)
    assert validate(dict(d, coverage="complete", gaps=[]), ANALYSIS, META)
    assert validate(dict(d, contributions=[]), ANALYSIS, META)
    d["metric"]["subtotal"] = d["metric"].pop("total")
    assert validate(d, ANALYSIS, META)
    d = inventory()
    d.update(coverage="partial", gaps=["缺其他指标"])
    d["inventory"][0]["parts"][0]["value"]["quantity"] = 14
    assert validate(d, LCI, META)[0]["code"] == "sum"


def _subtotal():
    d = comparison()
    d.update(coverage="partial", gaps=["冷却水缺因子"])
    d["metric"].pop("total")
    d["metric"].update(
        kind="factor_estimate",
        subtotal=value(7),
        subtotal_scope={"included": ["fuel", "credit"], "excluded": ["water"]},
    )
    for c, key, q, f in zip(
        d["contributions"], ("fuel", "credit"), (3, 1), (3, -2), strict=True
    ):
        c.update(
            id=key,
            activity=value(q, "MJ"),
            factor=value(f, "g/MJ"),
            amount=value(q * f),
        )
    d["scenarios"][0].update(
        parameter="燃料",
        before=value(3, "MJ"),
        after=value(4, "MJ"),
        result=value(10),
        delta=value(3),
        scope="subtotal",
        changed_id="fuel",
        changed_field="activity",
    )
    return d


@pytest.mark.parametrize(
    "mutation",
    [
        "scope",
        "omitted",
        "overlap",
        "unknown",
        "not_baseline",
        "changed_missing",
        "changed_excluded",
        "inconsistent",
        "delta",
        "quantity_unit",
        "share",
        "relative",
    ],
)
def test_partial_scenarios_do_not_change_the_scope_or_denominator(mutation):
    d = _subtotal()
    assert not validate(d, ANALYSIS, META)
    s = d["scenarios"][0]
    m = d["metric"]
    if mutation == "scope":
        del s["scope"]
    if mutation == "omitted":
        del m["subtotal_scope"]
    if mutation == "overlap":
        m["subtotal_scope"]["excluded"].append("fuel")
    if mutation == "unknown":
        m["subtotal_scope"]["included"].append("unlisted")
    if mutation == "not_baseline":
        s["before"]["quantity"] = 4
    if mutation == "changed_missing":
        del s["changed_id"]
    if mutation == "changed_excluded":
        s["changed_id"] = "water"
    if mutation == "inconsistent":
        s.update(result=value(12), delta=value(5))
    if mutation == "delta":
        s["delta"]["quantity"] = 0
    if mutation == "quantity_unit":
        s["result"]["unit"] = "kg"
    if mutation == "share":
        d["contributions"][0]["share_pct"] = 100
    if mutation == "relative":
        s["relative_pct"] = 100
    assert validate(d, ANALYSIS, META)


def test_subtotal_recomputed_requires_covered_row_and_adopts_actual_receipt(
    tmp_path, monkeypatch
):
    import json

    from backend.lca import calculations
    from harness.tools.calculation.main import call

    c = _editor(tmp_path, ANALYSIS)
    folder = calculations.directory(c.project, "run")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    monkeypatch.delenv("LCA_CALC_DRAFT", raising=False)
    d = _subtotal()
    result = json.loads(
        call(
            "evaluate",
            dict(
                expression="q*f+credit",
                unit="g",
                inputs=[
                    dict(name="q", **value(3, "MJ")),
                    dict(name="f", **value(4, "g/MJ")),
                    dict(name="credit", **value(-2)),
                ],
            ),
        )
        .content[0]
        .text
    )
    assert result["ok"] and result["quantity"] == 10
    s = d["scenarios"][0]
    s.update(
        basis="recomputed",
        parameter="因子",
        before=value(3, "g/MJ"),
        after=value(4, "g/MJ"),
        changed_field="factor",
    )
    s["result"]["calculation"] = {
        k: result[k] for k in ("calculation_id", "inputs", "formula")
    }
    assert c.call("edit", path="", fields=d)["ok"]
    assert c.call("validate")["valid"]
    assert c.call("edit", path="/scenarios/0/result", fields={"quantity": 9})["ok"]
    assert c.call("validate")["errors"][0]["code"] == "reference"
    assert not c.call("deliver")["accepted"]
    assert c.call("read")["ok"]
    assert c.call("edit", path="/scenarios/0/result", fields={"quantity": 10})["ok"]
    assert c.call("deliver")["receipt"]["calculations"] == {
        result["calculation_id"]: result
    }
    del s["changed_id"], s["changed_field"]
    assert validate(d, ANALYSIS, META)[0]["code"] == "reference"


def test_partial_solver_must_reference_the_right_rows_and_variants(calculated):
    solver, ref, api = calculated
    d = comparison()
    d.update(
        solver=solver, upstream=[ref], coverage="partial", gaps=["只摘录正向贡献和高值"]
    )
    d["metric"].update(target_id="air", direction="output", total=value(0, "g", ref))
    d["contributions"].pop()
    row = d["contributions"][0]
    row.update(process_id="process", flow_id="product")
    row["amount"]["ref"] = ref.replace("inventory", "/contributions")
    s = d["scenarios"][0]
    s.update(basis="openlca", variant="high")
    s["result"]["ref"] = ref.replace("inventory", "/scenarios") + "/high"
    c = api(ANALYSIS)
    assert not c.validate(d)
    for val, bad in [
        (row["amount"], "/contributions/1"),
        (s["result"], "scenarios/0/low"),
        (d["metric"]["total"], "impacts/0"),
        (row["amount"], "/inventory/0"),
    ]:
        old = val["ref"]
        val["ref"] = ref.split("#")[0] + "#" + bad
        assert c.validate(d)[0]["code"] == "system"
        val["ref"] = old
    row["amount"]["quantity"] += 1
    assert c.validate(d)[0]["code"] == "system"
