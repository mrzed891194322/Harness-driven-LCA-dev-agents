"""Narrow foreground editor actions: required fields, locators, rollback, grants."""

from io import BytesIO

import pytest
from openpyxl import Workbook
from pypdf import PdfWriter

from backend.lca.contracts import initial_draft
from backend.lca.control import descriptors
from backend.lca.definitions import Catalog, validate
from backend.lca.foreground_actions import ACTIONS
from backend.lca.storage import atomic_json
from tests.test_foreground_items import editor as legacy_editor
from tests.test_lca_contract import SCHEMA
from tests.test_mapping_actions import compute, make, ok
from tests.test_text_evidence import stage

EDITOR_CONTROLS = [
    "read",
    "read_source",
    "read_receipt",
    "inspect_schema",
    "validate",
    "deliver",
    "set_summary",
    "declare_no_data",
    "add_flows",
    "add_observations",
    "add_parameters",
    "add_missing",
    "add_missing_observations",
    "add_missing_parameters",
    "add_grouped_flows",
    "add_grouped_subtotal",
    "group_items",
    "adopt_calculated_flow",
    "adopt_calculated_observation",
    "adopt_calculated_parameter",
    "add_derived_flow",
    "add_derived_observation",
    "add_derived_parameter",
    "correct_item",
    "remove_item",
]


def pdf_bytes(text="Meter 17 kWh"):
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=120, height=120)
    writer.add_blank_page(width=120, height=120)
    writer.write(buffer)
    return buffer.getvalue()


def narrow_editor(tmp_path, raw=b"batch 5 kg\nA 3 kg\nB 2 kg\nrate 4 kg/d\ncount 6\n"):
    project, metadata, source = stage(tmp_path, raw)
    metadata["source_ids"] = [source["id"]]
    metadata["plan_fields"] = {"basis": "batch"}
    atomic_json(
        project._file(".run.json"),
        dict(run_id="trial", output="foreground", revision=0, version="v1"),
    )
    spec = dict(
        key="foreground",
        run_id="trial",
        owner="trial--0",
        checkpoint=False,
        schema=SCHEMA,
        sources=[source],
        metadata=metadata,
        agents={
            "editor": dict(grouped=True, controls=list(EDITOR_CONTROLS)),
        },
        delivery={"by": "editor"},
    )
    project.start("foreground", "trial--0", initial_draft(SCHEMA))
    return make(project, spec, tmp_path, "editor")


def flow_row(**changes):
    return dict(
        dict(
            id="a",
            flow="A",
            process="P",
            kind="material",
            exchange="external_input",
            ref="S1#L2",
            value=3,
            unit="kg",
        ),
        **changes,
    )


def required_sets(schema):
    return set(schema.get("required") or [])


def test_narrow_actions_have_unconditional_required_fields_and_single_rows_shape(
    tmp_path,
):
    c = narrow_editor(tmp_path)
    assert "edit" not in c.tools
    for name in (
        "add_flows",
        "add_observations",
        "add_parameters",
        "add_missing",
        "add_grouped_flows",
    ):
        schema = c.tools[name]["inputSchema"]
        assert "rows" in schema["properties"] or name == "add_grouped_flows"
        if name != "add_grouped_flows":
            assert schema["required"] == ["rows"]
            row = schema["properties"]["rows"]["items"]
            optional = {"reason"} if name == "add_missing" else set()
            assert set(row["properties"]) - set(row["required"]) == optional
            assert "calculation_id" not in row["properties"]
            assert "correction" not in row["properties"]
            for key in ("id", "flow", "process", "kind"):
                assert key in row["required"]
        else:
            assert set(schema["required"]) == {"total", "components"}
            total = schema["properties"]["total"]
            assert set(total["required"]) == set(total["properties"])
    flow = c.tools["add_flows"]["inputSchema"]["properties"]["rows"]["items"]
    assert "exchange" in flow["required"] and "basis" not in flow["properties"]
    parameter = c.tools["add_parameters"]["inputSchema"]["properties"]["rows"]["items"]
    assert "basis" in parameter["required"] and "exchange" not in parameter["properties"]
    observation = c.tools["add_observations"]["inputSchema"]["properties"]["rows"][
        "items"
    ]
    assert {"basis", "exchange"} <= set(observation["required"])
    adopt_flow = c.tools["adopt_calculated_flow"]["inputSchema"]
    assert "exchange" in adopt_flow["required"]
    adopt_parameter = c.tools["adopt_calculated_parameter"]["inputSchema"]
    assert "exchange" not in adopt_parameter["properties"]
    assert "basis" in adopt_parameter["required"]
    adopt_observation = c.tools["adopt_calculated_observation"]["inputSchema"]
    assert {"basis", "exchange", "calculation_id"} <= set(adopt_observation["required"])
    for name in (
        "add_derived_flow",
        "add_derived_observation",
        "add_derived_parameter",
    ):
        schema = c.tools[name]["inputSchema"]
        assert set(schema["properties"]) - set(schema["required"]) == {"ref", "quantity"}
        assert schema["additionalProperties"] is False
        assert "calculation_id" not in schema["properties"]
        for key in ("id", "flow", "process", "kind", "formula", "inputs"):
            assert key in schema["required"]
        item = schema["properties"]["inputs"]["items"]
        assert item["additionalProperties"] is False
        assert set(item["required"]) == {"name"}
        assert {"ref", "observation", "item_id", "calculation_id"} <= set(
            item["properties"]
        )


def test_foreground_editor_catalog_hides_schema_edit_and_keeps_read_tools():
    from pathlib import Path

    from backend.lca.planning import Plan, _assignment

    root = Path(__file__).resolve().parents[2]
    catalog = Catalog(root)
    assigned = _assignment(
        root,
        catalog.nodes["foreground"],
        Plan(workflow="foreground"),
        schema=catalog.schemas["foreground"],
        sources=[dict(id="source-a")],
    )
    editor = assigned["agents"]["editor"]
    calculator = assigned["agents"]["calculator"]
    reviewer = assigned["agents"]["reviewer"]
    for role in (editor, calculator, reviewer):
        assert "供后续 LCI 映射与建模使用" in role["prompt"]
        assert "场景与动作" not in role["prompt"]
        assert "provider_receipt_id" not in role["prompt"]
    for op in ACTIONS:
        name = "schema." + op
        assert name in editor["operations"]
        for role in (calculator, reviewer):
            assert name not in role["operations"] and name not in role["prompt"]
    assert "schema.edit" not in editor["operations"]
    assert "schema.add_flows" in editor["operations"]
    assert "schema.add_derived_flow" in editor["operations"]
    assert "schema.add_derived_observation" in editor["operations"]
    assert "schema.add_derived_parameter" in editor["operations"]
    assert "schema.read" in editor["operations"]
    assert "schema.inspect" in editor["operations"]
    assert "schema.validate" in editor["operations"]
    assert "schema.edit" in calculator["operations"]
    assert "schema.edit" not in reviewer["operations"]
    spec = dict(
        schema=catalog.schemas["foreground"],
        sources=[dict(id="source-a")],
        metadata={"sources": [dict(id="source-a")], "source_ids": ["source-a"]},
        agents=assigned["agents"],
        delivery=assigned["delivery"],
        key="foreground",
    )
    tools = descriptors(spec, "editor")
    assert "edit" not in tools
    assert "add_flows" in tools
    assert "add_derived_flow" in tools
    assert "correct_item" in tools
    assert "不改变任务或授权" in tools["shared_read"]["description"]
    assert "本行" in tools["add_flows"]["inputSchema"]["properties"]["rows"][
        "items"
    ]["properties"]["to_unit"]["description"]
    for name in ("add_grouped_flows", "add_grouped_subtotal", "group_items"):
        fields = tools[name]["inputSchema"]["properties"]
        if "total" in fields:
            fields = fields["total"]["properties"]
        assert "计入" in fields["map_as"]["description"]
    calc_tools = descriptors(spec, "calculator")
    assert "edit" in calc_tools
    assert "items" in calc_tools["edit"]["inputSchema"]["properties"]


def test_text_table_and_pdf_locators_are_accepted(tmp_path):
    text = narrow_editor(tmp_path / "text")
    ok(text, "read")
    ok(text, "add_flows", rows=[flow_row()])
    assert ok(text, "read")["data"]["data"]["items"][0]["trace"][0]["ref"] == "s-actual#L2"

    book = Workbook()
    book.active["B2"] = 3
    payload = BytesIO()
    book.save(payload)
    sheet = narrow_editor(tmp_path / "sheet", payload.getvalue())
    ok(sheet, "read")
    ok(sheet, "add_flows", rows=[flow_row(ref="S1#Sheet!B2")])
    assert ok(sheet, "read")["data"]["data"]["items"][0]["quantity"] == 3

    pdf = narrow_editor(tmp_path / "pdf", pdf_bytes())
    ok(pdf, "read")
    ok(pdf, "add_flows", rows=[flow_row(ref="S1#p.1", value=17, unit="kWh")])
    row = ok(pdf, "read")["data"]["data"]["items"][0]
    assert row["trace"][0]["ref"] == "s-actual#p.1"
    before = ok(pdf, "read")
    bad = pdf.call(
        "add_flows",
        rows=[flow_row(id="b", flow="B", ref="S1#p.9", value=17, unit="kWh")],
    )
    assert not bad["ok"]
    assert "rows[0] (id=b)" in bad["error"]
    assert ok(pdf, "read") == before
    ok(
        pdf,
        "add_flows",
        rows=[flow_row(id="c", flow="C", ref="S1#p.1@0.5,0,1,0.5", value=17, unit="kWh")],
    )


def test_any_row_failure_rolls_back_without_revision_change(tmp_path):
    c = narrow_editor(tmp_path)
    before = ok(c, "read")
    reply = c.call(
        "add_flows",
        rows=[
            flow_row(),
            flow_row(id="b", flow="B", ref="S1#L3", value=2, unit="g"),
        ],
    )
    assert not reply["ok"]
    assert "rows[1] (id=b)" in reply["error"]
    assert "只需传" not in reply["error"]
    assert ok(c, "read") == before
    assert ok(c, "read")["revision"] == before["revision"]


def test_evidence_protection_rejects_mismatched_cell_and_raw_rewrite(tmp_path):
    book = Workbook()
    book.active["B2"] = 3
    payload = BytesIO()
    book.save(payload)
    c = narrow_editor(tmp_path, payload.getvalue())
    before = ok(c, "read")
    reply = c.call("add_flows", rows=[flow_row(ref="S1#Sheet!B2", value=9)])
    assert not reply["ok"]
    assert ok(c, "read") == before
    ok(c, "add_flows", rows=[flow_row(ref="S1#Sheet!B2")])
    saved = ok(c, "read")
    tamper = c.call(
        "correct_item",
        item_id="a",
        ref="S1#Sheet!B2",
        value=3,
        reason="same",
        decision="adopted",
    )
    assert not tamper["ok"]
    assert ok(c, "read")["data"]["data"]["items"][0]["trace"][0]["raw"]["value"] == 3
    assert ok(c, "read")["revision"] == saved["revision"]


def test_inspect_empty_path_still_previews_root(tmp_path):
    c = narrow_editor(tmp_path)
    preview = ok(c, "inspect_schema", path="")
    dumped = ok(c, "inspect_schema")
    assert preview["ok"] and dumped["ok"]
    assert preview != dumped


def test_parameter_and_observation_receipts_and_grouped_submit(tmp_path, monkeypatch):
    from backend.lca import calculations

    c = narrow_editor(tmp_path)
    folder = calculations.directory(c.project, "trial")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    ok(c, "read")
    ok(c, "add_flows", rows=[flow_row()])
    rid = compute(
        expression="x/2",
        inputs=[dict(name="x", quantity=3, unit="kg", item_id="a")],
        unit="kg",
    )
    ok(
        c,
        "adopt_calculated_flow",
        id="half",
        flow="half",
        process="P",
        kind="material",
        exchange="internal_output",
        calculation_id=rid,
    )
    param = compute(expression="6", unit="1")
    ok(
        c,
        "adopt_calculated_parameter",
        id="n",
        flow="count",
        process="P",
        kind="count",
        basis="batch",
        calculation_id=param,
    )
    obs = compute(expression="4", unit="kg/d")
    ok(
        c,
        "adopt_calculated_observation",
        id="rate",
        flow="rate",
        process="P",
        kind="material",
        basis="day",
        exchange="external_input",
        calculation_id=obs,
    )
    rows = {row["id"]: row for row in ok(c, "read")["data"]["data"]["items"]}
    assert rows["half"]["role"] == "flow" and rows["half"]["quantity"] == 1.5
    assert rows["n"]["role"] == "parameter" and "exchange" not in rows["n"]
    assert rows["rate"]["role"] == "observation" and rows["rate"]["basis"] == "day"

    grouped = narrow_editor(
        tmp_path / "group", b"plant 14 kg\nline 14 kg\nresin 14 kg\n"
    )
    ok(grouped, "read")
    ok(
        grouped,
        "add_grouped_flows",
        total=flow_row(
            id="plant",
            flow="plant",
            ref="S1#L1",
            value=14,
            map_as="components",
        ),
        components=[
            flow_row(id="resin", flow="resin", ref="S1#L3", value=14),
        ],
    )
    recorded = ok(grouped, "read")["data"]["data"]["items"]
    assert recorded[0]["role"] == "total" and recorded[1]["parent_id"] == "plant"


def test_validate_does_not_detect_ungrouped_duplicate_metering():
    items = []
    for key, quantity in (("total", 5), ("part", 5)):
        items.append(
            dict(
                id=key,
                role="flow",
                flow=key,
                process="P",
                scenario="未指定",
                kind="material",
                quantity=quantity,
                unit="kg",
                basis="batch",
                state="known",
                direction="input",
                exchange="external",
                trace=[
                    dict(
                        origin="source",
                        actor="editor",
                        fields=["quantity"],
                        ref="s-actual#L1",
                        raw=dict(value=quantity, unit="kg"),
                    )
                ],
            )
        )
    doc = dict(
        type="foreground@5",
        id="foreground",
        context={},
        coverage="complete",
        gaps=[],
        reference_flow=dict(name="batch", quantity=5, unit="kg"),
        data={"items": items},
    )
    issues = validate(doc, SCHEMA, {"source_ids": ["s-actual"]})
    assert issues == []


def test_legacy_items_path_still_available_to_calculator_role(tmp_path):
    c = legacy_editor(tmp_path)
    ok(c, "read")
    assert "edit" in c.tools
    from tests.test_foreground_items import item

    ok(c, "edit", items=[item()])
    assert ok(c, "read")["data"]["data"]["items"][0]["id"] == "a"


def test_add_flows_rejects_unknown_fields_without_listing_whitelists(tmp_path):
    c = narrow_editor(tmp_path)
    before = ok(c, "read")
    reply = c.call("add_flows", rows=[flow_row()], extra=True)
    assert not reply["ok"]
    assert "只需传" not in reply.get("error", "")
    missing = c.call("add_flows", rows=[{k: v for k, v in flow_row().items() if k != "unit"}])
    assert not missing["ok"]
    assert ok(c, "read") == before


def derived_flow(**changes):
    return dict(
        dict(
            id="half",
            flow="half",
            process="P",
            kind="material",
            exchange="internal_output",
            quantity=1.5,
            unit="kg",
            ref="S1#L2",
            formula="x/2",
            inputs=[dict(name="x", quantity=3, unit="kg", item_id="a")],
        ),
        **changes,
    )


def test_manual_derived_rows_register_and_deliver(tmp_path):
    c = narrow_editor(tmp_path)
    ok(c, "read")
    ok(c, "add_flows", rows=[flow_row()])
    ok(c, "add_derived_flow", **derived_flow())
    ok(
        c,
        "add_derived_parameter",
        id="n",
        flow="count",
        process="P",
        kind="count",
        basis="batch",
        quantity=6,
        unit="1",
        ref="S1#L5",
        formula="a*2",
        inputs=[dict(name="a", quantity=3, unit="1")],
    )
    ok(
        c,
        "add_derived_observation",
        id="rate",
        flow="rate",
        process="P",
        kind="material",
        basis="day",
        exchange="external_input",
        quantity=4,
        unit="kg/d",
        ref="S1#L4",
        formula="b",
        inputs=[dict(name="b", quantity=4, unit="kg/d")],
    )
    rows = {row["id"]: row for row in ok(c, "read")["data"]["data"]["items"]}
    trace = rows["half"]["trace"][0]
    assert trace["origin"] == "derived"
    assert "calculation_id" not in trace
    assert trace["formula"] == "x/2"
    assert trace["inputs"][0]["item_id"] == "a"
    assert rows["n"]["role"] == "parameter" and "exchange" not in rows["n"]
    assert rows["rate"]["role"] == "observation" and rows["rate"]["basis"] == "day"
    ok(
        c,
        "set_summary",
        reference_flow=dict(name="batch", quantity=5, unit="kg"),
        coverage="complete",
        gaps=[],
    )
    preview = ok(c, "validate")
    assert preview["valid"], preview
    delivered = c.call("deliver")
    assert delivered.get("accepted") or delivered.get("ok"), delivered
    assert "edit" not in c.tools


def test_manual_derived_rejects_invalid_formula_inputs_and_keeps_revision(tmp_path):
    c = narrow_editor(tmp_path)
    ok(c, "read")
    ok(c, "add_flows", rows=[flow_row()])
    before = ok(c, "read")

    missing_formula = dict(derived_flow())
    del missing_formula["formula"]
    reply = c.call("add_derived_flow", **missing_formula)
    assert not reply["ok"]
    assert ok(c, "read")["revision"] == before["revision"]

    missing_inputs = dict(derived_flow())
    del missing_inputs["inputs"]
    reply = c.call("add_derived_flow", **missing_inputs)
    assert not reply["ok"]
    assert ok(c, "read") == before

    reply = c.call(
        "add_derived_flow",
        **derived_flow(inputs=[dict(name="x", quantity=3, unit="kg", item_id="missing")]),
    )
    assert not reply["ok"]
    assert ok(c, "read")["revision"] == before["revision"]

    reply = c.call(
        "add_derived_flow",
        **derived_flow(
            id="loop",
            flow="loop",
            quantity=3,
            formula="x",
            inputs=[dict(name="x", quantity=3, unit="kg", item_id="loop")],
        ),
    )
    assert not reply["ok"]
    assert ok(c, "read")["revision"] == before["revision"]

    reply = c.call("add_derived_flow", **derived_flow(quantity=9))
    assert not reply["ok"]
    assert "quantity" in reply["error"]
    assert ok(c, "read") == before
    assert "edit" not in c.tools
    assert c.call("edit", changes=[{"op": "replace", "path": "", "value": {}}])[
        "code"
    ] == "permission_denied"


def test_batch_errors_use_the_correct_document_and_preserve_the_draft(tmp_path):
    c = narrow_editor(tmp_path)
    ok(c, "read")
    ok(
        c,
        "add_flows",
        rows=[flow_row(), flow_row(id="b", flow="B", ref="S1#L3", value=2)],
    )
    before = ok(c, "read")
    for unit, value in [("kg", 99), ("kg/day", 5)]:
        # Missing literal (batch index) and invalid unit (full draft index).
        bad = c.call(
            "add_flows", rows=[flow_row(id="new", ref="S1#L1", value=value, unit=unit)]
        )
        assert not bad["ok"] and "rows[0] (id=new)" in bad["error"], bad
        assert ok(c, "read") == before

    group = c.call(
        "add_grouped_flows",
        total=flow_row(id="all", ref="S1#L1", value=100, map_as="total"),
        components=[flow_row(id="part", flow="part")],
    )
    assert not group["ok"] and "total (id=all)" in group["error"]
    assert "推算" in group["error"]
    assert ok(c, "read") == before


@pytest.mark.parametrize(
    "action", ["add_missing", "add_missing_observations", "add_missing_parameters"]
)
def test_missing_marker_keeps_reason_separate_and_rejects_false_dashes(
    tmp_path, action
):
    c = narrow_editor(tmp_path, b"A-1 | -2 | kg\nB | - | kg\nC | [absent] | kg\n")
    ok(c, "read")
    entry = flow_row(missing="-", reason="no measured quantity")
    del entry["value"], entry["unit"]
    if action != "add_missing":
        entry["basis"] = "shift"
    if action == "add_missing_parameters":
        del entry["exchange"]
    ok(c, action, rows=[entry])
    row = ok(c, "read")["data"]["data"]["items"][0]
    assert row["state"] == "unknown" and row["quantity"] is None
    assert row["trace"][0]["raw"] == {"value": "-"}
    assert row["trace"][1]["reason"] == row["reason"] == entry["reason"]
    before = ok(c, "read")
    for marker in ("-", "-2", "0", "no measured quantity"):
        res = c.call(action, rows=[dict(entry, id="bad", ref="S1#L1", missing=marker)])
        assert not res["ok"] and "(id=bad)" in res["error"], res
        assert ok(c, "read") == before
    ok(c, action, rows=[dict(entry, id="second", ref="S1#L3", missing="[absent]")])


def test_same_summary_flows_and_groups_preserve_revision(tmp_path):
    c = narrow_editor(tmp_path)
    ok(c, "read")
    for action, payload in [
        (
            "set_summary",
            dict(
                reference_flow=dict(name="batch", quantity=5, unit="kg"),
                coverage="complete",
                gaps=[],
            ),
        ),
        (
            "add_flows",
            dict(rows=[flow_row(), flow_row(id="t", flow="all", ref="S1#L1", value=5)]),
        ),
        ("group_items", dict(total_id="t", component_ids=["a"], map_as="total")),
    ]:
        first = ok(c, action, **payload)
        second = ok(c, action, **payload)
        assert second["unchanged"] and second["revision"] == first["revision"]
    changed = ok(c, "group_items", **dict(payload, map_as="components"))
    assert changed["revision"] == second["revision"] + 1


def test_derived_totals_from_known_ids_keep_parents_and_raw_evidence(tmp_path):
    c = narrow_editor(tmp_path, b"plant 2 kg\nline 1250 g\nother 750 g\n")
    ok(c, "read")
    ok(
        c,
        "add_flows",
        rows=[
            flow_row(id="all", flow="plant", ref="S1#L1", value=2),
            flow_row(value=1250, unit="g"),
            flow_row(id="b", flow="B", ref="S1#L3", value=750, unit="g"),
        ],
    )
    subtotal = dict(
        id="section",
        flow="section",
        process="plant",
        kind="material",
        exchange="external_input",
        unit="kg",
        formula="=(a+b)/1000",
        inputs=[dict(name="a", item_id="a"), dict(name="b", item_id="b")],
    )
    result = ok(c, "add_derived_flow", **subtotal)
    assert result["quantity"] == 2 and result["unit"] == "kg"
    ok(c, "group_items", total_id="all", component_ids=["section"], map_as="components")
    ok(c, "group_items", total_id="section", component_ids=["a", "b"], map_as="total")
    before = ok(c, "read")
    data = before["data"]
    rows = {r["id"]: r for r in data["data"]["items"]}
    assert rows["section"]["parent_id"] == "all"
    assert rows["section"]["trace"][0]["inputs"][0] == dict(
        name="a", item_id="a", quantity=1250, unit="g"
    )
    assert rows["a"]["trace"][0]["raw"] == dict(value=1250, unit="g")
    assert rows["a"]["parent_id"] == "section"
    bad = c.call(
        "group_items", total_id="section", component_ids=["all"], map_as="total"
    )
    assert not bad["ok"] and "循环" in bad["error"]
    assert ok(c, "read") == before
    ok(
        c,
        "set_summary",
        reference_flow=dict(name="batch", quantity=2, unit="kg"),
        coverage="complete",
        gaps=[],
    )
    assert ok(c, "validate")["valid"]


def test_short_inputs_reject_conflicts_and_require_evidence(tmp_path):
    c = narrow_editor(tmp_path)
    ok(c, "read")
    ok(c, "add_flows", rows=[flow_row()])
    before = ok(c, "read")
    args = derived_flow()
    del args["ref"], args["quantity"]
    for operand in [
        dict(item_id="missing"),
        dict(item_id="a", unit="g"),
        dict(item_id="a", quantity=120),
        dict(item_id="a", calculation_id="calc_" + "a" * 24),
        dict(quantity=3, unit="kg"),
        dict(ref="S1#L3", quantity=3, unit="kg"),
    ]:
        result = c.call(
            "add_derived_flow", **dict(args, inputs=[dict(name="x", **operand)])
        )
        assert not result["ok"], result
        assert ok(c, "read") == before
    ok(c, "add_derived_flow", **dict(args, inputs=[dict(name="x", item_id="a")]))


def test_short_inputs_resolve_authorized_receipts_with_exact_precision(
    tmp_path, monkeypatch
):
    from backend.lca import calculations

    c = narrow_editor(tmp_path)
    folder = calculations.directory(c.project, "trial")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    ok(c, "read")
    rid = compute(expression="1/3", unit="kg")
    ok(
        c,
        "adopt_calculated_flow",
        id="third",
        flow="third",
        process="P",
        kind="material",
        exchange="external_input",
        calculation_id=rid,
    )
    args = derived_flow(
        id="whole", formula="x*3", inputs=[dict(name="x", item_id="third")]
    )
    del args["quantity"], args["ref"]
    out = ok(c, "add_derived_flow", **args)
    assert out["quantity"] == 1
    row = ok(c, "read")["data"]["data"]["items"][-1]
    assert row["trace"][0]["inputs"][0]["calculation_id"] == rid
    before = ok(c, "read")
    c.spec["agents"]["editor"]["controls"].remove("read_receipt")
    (tmp_path / "denied").mkdir()
    denied = make(c.project, c.spec, tmp_path / "denied", "editor")
    ok(denied, "read")
    assert "adopt_calculated_flow" not in denied.tools
    assert (
        "calculation_id"
        not in denied.tools["add_derived_flow"]["inputSchema"]["properties"]["inputs"][
            "items"
        ]["properties"]
    )
    assert denied.call("add_derived_flow", **dict(args, id="other")) == denied.denied()
    assert ok(denied, "read") == before
