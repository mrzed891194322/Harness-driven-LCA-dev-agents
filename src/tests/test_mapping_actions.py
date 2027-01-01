"""Exercise the business actions using real staged inputs and the ordinary delivery path."""

import hashlib
import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from backend.lca import calculations, mapping_receipts
from backend.lca.control import Control
from backend.lca.definitions import load_schema, validate
from backend.lca.storage import Project, atomic_json
from harness.tools.calculation.main import call

SCHEMAS = Path(__file__).resolve().parents[2] / "harness/schemas"
PRIMARY = "provider_" + "c" * 24
ALT = "provider_" + "d" * 24


def compute(**kwargs):
    response = call("evaluate", kwargs)
    assert not response.is_error
    return json.loads(response.content[0].text)["calculation_id"]


@pytest.fixture
def editor(tmp_path, monkeypatch):
    project = Project(tmp_path, "temporary", workspace=True)
    atomic_json(
        project._file(".run.json"),
        dict(run_id="trial", output="mapping", revision=0, version="v1"),
    )
    sources = []
    for sid, name in [("src", "record.txt"), ("sheet", "meter.xlsx")]:
        path = project._file(f"sources/{sid}/raw")
        path.parent.mkdir(parents=True)
        if sid == "src":
            path.write_text(
                "交班记录\n实收 13 kg\n周转瓶 3 kg\n合格品 6 件\n第二批 8 kg\n",
                encoding="utf8",
            )
        else:
            book = Workbook()
            book.active.title = "Utility"
            book.active["C4"] = 36
            book.save(path)
        sources.append(
            dict(
                id=sid, name=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest()
            )
        )
    folder = calculations.directory(project, "trial")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    for rid, pid, unit in [(PRIMARY, "plant", "kg"), (ALT, "seller", "kWh")]:
        atomic_json(
            mapping_receipts.directory(project, "trial") / (rid + ".json"),
            dict(
                ok=True,
                provider_receipt_id=rid,
                process_id=pid,
                process_name="supplier " + pid,
                flow_id="f" + pid,
                flow_name="bottled input" if pid == "plant" else "power",
                unit=unit,
                flow_description="net output",
                reference_amount=1,
                location={"name": "local"},
                process_description="Includes final sorting.",
                transport_inputs={"status": "none_detected"},
            ),
        )
    spec = dict(
        schema=load_schema(SCHEMAS / "mapping.json"),
        run_id="trial",
        key="mapping",
        owner="trial--0",
        checkpoint=False,
        agents={
            k: dict(write=write, contacts=[])
            for k, write in [("editor", True), ("search", True), ("observer", False)]
        },
        metadata=dict(sources=sources, source_ids=[s["id"] for s in sources]),
        sources=sources,
        delivery={"by": "editor"},
        inputs={},
    )
    project.start(
        "mapping",
        "trial--0",
        dict(
            id="mapping",
            type="mapping@4",
            context={"database_status": "unknown"},
            coverage="partial",
            gaps=[],
            data=dict(items=[]),
        ),
    )
    return make(project, spec, tmp_path, "editor")


def make(project, spec, tmp, actor):
    turn = tmp / actor
    turn.mkdir(exist_ok=True)
    return Control(project, spec, actor, turn)


def ok(c, operation, /, **kw):
    if operation in ("send", "deliver", "pause") and "check_next" in c.tools:
        c.call("check_next")
    result = c.call(operation, **kw)
    assert result["ok"], result
    return result


def choose(**kwargs):
    return dict(
        dict(
            id="r",
            reason="physical quantities agree",
            state="matched",
            provider_receipt_id=PRIMARY,
            basis_quote="net output",
            boundary="clear",
            fulfillment="not_required",
            boundary_reason="factory output only",
        ),
        **kwargs,
    )


def direct(**kwargs):
    return choose(
        flow="resin",
        observations=[dict(source="S1", quote="实收 13 kg", value=13, unit="kg")],
        **kwargs,
    )


def test_observations_receipts_and_two_writers(editor, tmp_path):
    sources = editor.spec["sources"]
    calc = compute(
        expression="loaded - container",
        unit="kg",
        inputs=[
            dict(name="loaded", quantity=13, unit="kg", ref="src#L2"),
            dict(name="container", quantity=3, unit="kg", ref="src#L3"),
        ],
    )
    ok(editor, "read")
    first = ok(
        editor,
        "map_item",
        id="r",
        flow="product",
        reason="check net quantity",
        calculation_id=calc,
        observations=[
            dict(source=sources[0]["id"], quote="实收 13 kg", value=13, unit="kg"),
            dict(source="S1", line=3, value=3, unit="kg"),
        ],
    )
    assert first["quantity"] == 10 and first["state"] == "pending"
    search = make(editor.project, editor.spec, tmp_path, "search")
    ok(search, "read")
    ok(
        search,
        "map_item",
        id="r",
        alternatives=[dict(receipt=ALT, reason="not the same product")],
    )
    assert not editor.call("map_item", **choose())["ok"]
    ok(editor, "read")
    ok(
        editor,
        "map_item",
        **choose(fulfillment="included", scope_quote="Includes final sorting."),
    )
    doc = ok(editor, "read")["data"]
    row = doc["data"]["items"][0]
    assert [t["actor"] for t in row["trace"]] == ["editor"] * 3 + ["search", "editor"]
    assert [t["ref"] for t in row["trace"]][:3] == ["src#L2", "src#L3", calc]
    assert (
        row["trace"][2]["formula"] == "loaded - container"
        and row["selected"] == "plant"
    )
    assert row["candidates"][1]["geography"] == "local"
    ok(
        editor,
        "map_summary",
        database_status="available",
        reference_flow=dict(
            name="unit", observation=dict(source="S1", line=4, value=6, unit="pcs")
        ),
    )
    assert ok(editor, "read")["data"]["reference_flow"]["ref"] == "src#L4"
    assert ok(editor, "validate")["valid"]
    manifest = ok(editor, "deliver")["receipt"]
    assert manifest["accounting"][0]["quantity"] == 10
    assert set(manifest["provider_receipts"]) == {PRIMARY, ALT}
    assert list(manifest["calculations"]) == [calc]
    assert not editor.call("map_summary", gaps=[])["ok"]


def test_unknown_measurement_does_not_block_independent_conversion(editor):
    ok(editor, "read")
    result = ok(
        editor,
        "map_item",
        id="x",
        flow="unknown output",
        reason="composition missing",
        observations=[dict(source="src", value=13, unit="kg", line=2, field="gross")],
    )
    assert result["quantity"] is None
    conv = json.loads(
        call("convert", dict(quantity=36, from_unit="MJ", to_unit="kWh"))
        .content[0]
        .text
    )
    ans = ok(
        editor,
        "map_item",
        **choose(
            id="meter",
            flow="energy",
            observations=[dict(source="sheet", cell="Utility!C4", unit="MJ")],
            provider_receipt_id=ALT,
            conversion_id=conv["calculation_id"],
            basis_quote="power",
        ),
    )
    assert ans["quantity"] == 36 and ans["conversion"]["quantity"] == 10
    assert not editor.call("map_summary", database_status="available", gaps=[])["ok"]
    ok(editor, "map_summary", database_status="available", gaps=["missing composition"])
    doc = ok(editor, "read")["data"]
    assert (
        doc["coverage"] == "partial"
        and doc["data"]["items"][0]["trace"][0]["raw"]["value"] == 13
    )
    manifest = ok(editor, "deliver")["receipt"]
    assert [(t["id"], t["quantity"], t["unit"]) for t in manifest["accounting"]] == [
        ("meter", 10, "kWh")
    ]


def test_inventory_readonly_and_separate_service(editor):
    editor.spec["inputs"]["inventory"] = dict(
        data=dict(
            items=[
                dict(id=s, flow=s, quantity=q, unit="kg", state="known")
                for s, q in [("input", 8), ("service", 2)]
            ]
        )
    )
    ok(editor, "read")
    ok(
        editor,
        "map_item",
        **choose(inventory_id="input", fulfillment="separate", covered_by="extra"),
    )
    assert not editor.call("map_summary", database_status="available")["ok"]
    ok(editor, "map_item", **choose(id="extra", inventory_id="service"))
    assert ok(editor, "map_summary", database_status="available")["ready"] == 2
    assert ok(editor, "read")["data"]["data"]["items"][0]["quantity"] == 8
    ok(
        editor,
        "map_item",
        **choose(id="extra", replace=True, fulfillment="separate", covered_by="r"),
    )
    assert not ok(editor, "validate")["valid"]
    assert not editor.call("deliver")["ok"]


@pytest.mark.parametrize("scope", ["missing", "unknown"])
def test_imperfect_coverage_separate_from_overlap(editor, scope):
    ok(editor, "read")
    assert ok(editor, "map_item", **direct(fulfillment=scope))["status"] == "held"
    ok(editor, "map_summary", database_status="available", gaps=["coverage"])
    saved = ok(editor, "read")["data"]
    saved["data"]["items"][0]["adoption"]["status"] = "ready"
    assert any(x["code"] == "hold" for x in editor.validate(saved))
    assert ok(editor, "deliver")["receipt"]["accounting"] == []


@pytest.mark.parametrize(
    "patch",
    [
        {"fulfillment": "included", "scope_quote": "never supplied"},
        {"fulfillment": "included", "scope_quote": "net output"},
        {"basis_quote": "invented quantity basis"},
        {"provider_receipt_id": "provider_" + "7" * 24},
        {"conversion_id": "calc_" + "9" * 24},
        {"observations": [dict(source="src", line=2, value=3, unit="kg")]},
        {"observations": [dict(source="src", quote="实收 13 kg", value=8, unit="kg")]},
        {"observations": [dict(source="S2", cell="Utility!C4", value=7, unit="kg")]},
        {"observations": [dict(source="S3", line=2, value=13, unit="kg")]},
        {"actor": "invented"},
    ],
)
def test_bad_calls_do_not_modify_draft(editor, patch):
    before = ok(editor, "read")
    assert not editor.call("map_item", **{**direct(), **patch})["ok"]
    assert ok(editor, "read") == before


def test_write_rights_and_no_data(editor, tmp_path):
    obs = make(editor.project, editor.spec, tmp_path, "observer")
    assert not {"map_item", "map_summary"}.intersection(obs.tools)
    assert not editor.call("map_item", **direct())["ok"]
    ok(editor, "read")
    assert not editor.call("map_summary", no_data=True)["ok"]
    ok(
        editor,
        "map_summary",
        no_data=True,
        gaps=["outside scope"],
        evidence=["src#reviewed entire contents"],
    )
    assert ok(editor, "deliver")["receipt"]["accounting"] == []


def test_all_decision_references_but_not_unused_receipts_are_archived(editor):
    c = compute(
        expression="q*2", unit="kg", inputs=[dict(name="q", quantity=2, unit="kg")]
    )
    ok(editor, "read")
    ok(editor, "map_item", **direct())
    assert not editor.call(
        "map_summary", database_status="available", gaps=["other calc_" + "9" * 24]
    )["ok"]
    ok(editor, "map_summary", database_status="available", gaps=["alternative " + c])
    manifest = ok(editor, "deliver")["receipt"]
    assert c in manifest["calculations"]
    assert ALT not in manifest["provider_receipts"]


def test_v3_frozen_schema_stays_usable_without_new_actions(editor):
    editor.spec["schema"] = load_schema(SCHEMAS / "legacy/mapping-v3.json")
    from backend.lca.control import descriptors

    assert "map_item" not in descriptors(editor.spec, "editor")
    assert not validate(
        dict(
            id="old",
            type="mapping@3",
            context={},
            coverage="no_data",
            gaps=["no data"],
            data={"items": []},
            evidence=["a#checked"],
        ),
        editor.spec["schema"],
    )


def test_edit_by_schema_fields_and_old_patch_cannot_mix(editor, tmp_path):
    # Read permission for schema hints does not include write access to the actual draft.
    reader = make(editor.project, editor.spec, tmp_path, "observer")
    info = ok(
        reader, "inspect_schema", path="/data/items/-", values={"state": "matched"}
    )["schema"]
    assert not info["writable"] and "selected" in info["missing"]
    assert not reader.call(
        "edit", path="/context", fields={"database_status": "available"}
    )["ok"]
    ok(editor, "read")
    ok(editor, "edit", path="/context", fields={"database_status": "available"})
    assert not editor.call("edit", path="/context", fields={"database_status": "fake"})[
        "ok"
    ]
    assert not editor.call(
        "edit",
        path="/context",
        fields={"x": 3},
        changes=[{"op": "remove", "path": "/context"}],
    )["ok"]
    assert ok(editor, "read")["data"]["context"]["database_status"] == "available"


def test_custom_schema_switch_survives_form_edit(editor, tmp_path):
    # The form is driven by the supplied schema, with no mapping actions for custom types.
    spec = {
        **editor.spec,
        "key": "ticket",
        "owner": "trial--3",
        "schema": {
            "type": "object",
            "properties": {
                "stage": {
                    "type": "object",
                    "properties": {
                        "mode": {"enum": ["record", "defer"]},
                        "memo": {"type": "string"},
                        "units": {"type": "integer", "minimum": 1},
                    },
                    "if": {
                        "properties": {"mode": {"const": "defer"}},
                        "required": ["mode"],
                    },
                    "then": {"required": ["memo"]},
                    "else": {"required": ["units"]},
                }
            },
        },
    }
    editor.project.start(
        "ticket", "trial--3", {"stage": {"mode": "record", "units": 3}}
    )
    writer = make(editor.project, spec, tmp_path, "editor")
    assert "map_item" not in writer.tools and "map_summary" not in writer.tools
    ok(writer, "read")
    hint = ok(writer, "inspect_schema", path="/stage", values={"mode": "defer"})[
        "schema"
    ]
    assert hint["writable"] and hint["missing"] == ["memo"]
    ok(writer, "edit", path="/stage", fields={"mode": "defer"})
    assert not ok(writer, "validate")["valid"]
    ok(writer, "edit", path="/stage", fields={"memo": "requires a reading"})
    assert (
        ok(writer, "validate")["valid"]
        and ok(writer, "read")["data"]["stage"]["units"] == 3
    )


def test_bound_input_read_never_sets_the_edit_revision(editor, tmp_path):
    assert "input" not in editor.tools["read"]["inputSchema"]["properties"]
    assert not editor.call("read", input="inventory")["ok"]
    spec = {**editor.spec, "inputs": {"inventory": {"data": {"items": []}}}}
    editor = make(editor.project, spec, tmp_path, "editor")
    spec["metadata"]["mapping_ids"] = []
    assert ok(editor, "read", input="inventory", index=True)["mapping_ids"] == []
    assert editor.tools["read"]["inputSchema"]["properties"]["input"]["enum"] == [
        "inventory"
    ]
    assert (
        ok(editor, "read", input="inventory", revision=8)["data"]["data"]["items"] == []
    )
    assert not editor.call(
        "edit", path="/context", fields={"database_status": "available"}
    )["ok"]
    ok(editor, "read")
    assert not editor.call("read", revision=8)["ok"]


def test_cited_alternative_must_match_real_candidate(editor):
    ok(editor, "read")
    ok(
        editor,
        "map_item",
        **direct(alternatives=[{"receipt": ALT, "reason": "other region"}]),
    )
    ok(editor, "map_summary", database_status="available")
    draft = ok(editor, "read")["data"]
    assert not editor.validate(draft)
    draft["data"]["items"][0]["candidates"][0]["flow_id"] = "wrong"
    assert editor.validate(draft)[0]["code"] == "provider"
