"""Direct readings use the normal foreground draft, permissions and release checks."""

import hashlib
from copy import deepcopy
from io import BytesIO

import pytest
from openpyxl import Workbook

from backend.lca.contracts import initial_draft
from backend.lca.control import Control
from backend.lca.definitions import mapping_eligible
from backend.lca.storage import atomic_json
from tests.test_lca_contract import SCHEMA
from tests.test_mapping_actions import make, ok
from tests.test_text_evidence import stage


def editor(
    tmp_path,
    raw=b"batch 5 kg\nA 3 kg\nB 2 kg\nrate 4 kg/d\ncount 6\n",
    *,
    supplement=None,
):
    project, metadata, source = stage(tmp_path, raw)
    sources = [source]
    if supplement is not None:
        path = project._file("sources/s-review/raw")
        path.parent.mkdir(parents=True)
        path.write_bytes(supplement)
        review = dict(
            id="s-review",
            name="review.txt",
            sha256=hashlib.sha256(supplement).hexdigest(),
        )
        metadata["sources"].append(review)
        sources.append(dict(review, path=str(path)))
    metadata["source_ids"] = [s["id"] for s in sources]
    atomic_json(
        project._file(".run.json"),
        dict(run_id="trial", output="foreground", revision=0, version="v1"),
    )
    role = dict(
        grouped=True,
        controls=["read", "edit", "read_source", "read_receipt", "deliver"],
    )
    spec = dict(
        key="foreground",
        run_id="trial",
        owner="trial--0",
        checkpoint=False,
        schema=SCHEMA,
        sources=sources,
        metadata=metadata,
        agents={"editor": role},
        delivery={"by": "editor"},
    )
    project.start("foreground", "trial--0", initial_draft(SCHEMA))
    return make(project, spec, tmp_path, "editor")


def item(**changes):
    return dict(
        dict(
            id="a",
            flow="A",
            process="P",
            scenario="base",
            kind="material",
            direction="input",
            exchange="external",
            basis="batch",
            ref="S1#L2",
            value=3,
            unit="kg",
        ),
        **changes,
    )


def test_single_edit_with_replay_mixed_new_rows_and_delivery(tmp_path):
    c = editor(tmp_path)
    assert not c.call("edit", items=[item()])["ok"]
    before = ok(c, "read")
    result = ok(c, "edit", items=[item()])
    assert result["revision"] == before["revision"] + 1
    again = ok(c, "edit", items=[item(ref="s-actual#L2", role="flow")])
    assert again == result
    second = item(id="b", flow="B", ref="S1#L3", value=2)
    updated = ok(c, "edit", items=[item(), second])
    assert updated["revision"] == result["revision"] + 1
    doc = ok(c, "read")["data"]
    assert doc["coverage"] == "partial" and "reference_flow" not in doc
    a, b = doc["data"]["items"]
    assert [a["quantity"], b["quantity"]] == [3, 2]
    assert a["role"] == "flow" and a["state"] == "known"
    assert a["trace"] == [
        dict(
            origin="source",
            actor="editor",
            fields=["quantity"],
            raw=dict(value=3, unit="kg"),
            ref="s-actual#L2",
        )
    ]
    ok(
        c,
        "edit",
        path="",
        fields=dict(
            reference_flow=dict(name="batch", quantity=5, unit="kg"),
            coverage="complete",
        ),
    )
    assert ok(c, "deliver")["accepted"]


def test_grouping_and_non_flow_roles_do_not_infer_mapping(tmp_path):
    c = editor(tmp_path)
    ok(c, "read")
    parameter = item(
        id="n", role="parameter", flow="count", ref="S1#L5", value=6, unit="1"
    )
    del parameter["exchange"], parameter["direction"]
    rows = [
        item(role="component", parent_id="batch"),
        item(
            id="b", role="component", parent_id="batch", flow="B", ref="S1#L3", value=2
        ),
        item(
            id="batch",
            flow="Batch",
            role="total",
            map_as="components",
            ref="S1#L1",
            value=5,
        ),
        item(
            id="rate",
            flow="Rate",
            role="observation",
            ref="S1#L4",
            value=4,
            unit="kg/d",
        ),
        parameter,
    ]
    assert ok(c, "edit", items=rows) == ok(c, "edit", items=rows)
    assert mapping_eligible(ok(c, "read")["data"]) == ["a", "b"]


@pytest.mark.parametrize(
    "bad",
    [
        dict(id="a"),
        dict(flow="A", ref="s-actual#L2", value=3),
        dict(ref="S2#L3"),
        dict(ref="S1#L99"),
        dict(ref="S1#p4"),
        dict(value=12),
        dict(unit="g"),
        dict(unit="kg/d"),
        dict(value=True),
        dict(role="total"),
        dict(role="component", parent_id="missing"),
        dict(role="parameter"),
        dict(actor="author"),
        dict(trace=[]),
        dict(state="excluded"),
    ],
)
def test_invalid_second_reading_rolls_back_whole_batch(tmp_path, bad):
    c = editor(tmp_path)
    before = ok(c, "read")
    second = item(id="b", flow="B", ref="S1#L3", value=2)
    second.update(bad)
    reply = c.call("edit", items=[item(), second])
    assert not reply["ok"] and ok(c, "read") == before


def test_conflict_stale_read_and_changed_original(tmp_path):
    c = editor(tmp_path)
    other = make(c.project, c.spec, tmp_path, "editor")
    ok(c, "read")
    ok(other, "read")
    ok(c, "edit", items=[item()])
    before = ok(c, "read")
    assert not other.call("edit", items=[item()])["ok"]
    assert not c.call("edit", items=[item(flow="different")])["ok"]
    assert not c.call("edit", items=[item()], path="", fields={"id": "other"})["ok"]
    c.project._file("sources/s-actual/raw").write_bytes(b"other")
    assert not c.call("edit", items=[item()])["ok"]
    assert ok(c, "read") == before


@pytest.mark.parametrize("missing", ["read", "read_source", "edit", "grouped"])
def test_no_quick_reading_without_source_draft_and_write_access(tmp_path, missing):
    c = editor(tmp_path)
    spec = deepcopy(c.spec)
    role = spec["agents"]["editor"]
    if missing == "grouped":
        role.pop("grouped")
    else:
        role["controls"].remove(missing)
    restricted = make(c.project, spec, tmp_path, "editor")
    assert restricted.call("edit", items=[item()]) == Control.denied()
    assert not ok(c, "read")["data"]["data"]["items"]


def test_cell_must_be_numeric_literal_and_not_line_or_formula(tmp_path):
    data = BytesIO()
    workbook = Workbook()
    workbook.active["B2"] = 3
    workbook.active["B3"] = "=1+2"
    workbook.save(data)
    c = editor(tmp_path, data.getvalue())
    before = ok(c, "read")
    for ref in ("S1#L1", "S1#Sheet!B3", "S1#Sheet!B4", "S1#Sheet!B2:C2"):
        assert not c.call("edit", items=[item(ref=ref)])["ok"]
    assert not c.call("edit", items=[item(ref="S1#Sheet!B2", value=2)])["ok"]
    assert ok(c, "read") == before
    ok(c, "edit", items=[item(ref="S1#Sheet!B2")])
    assert ok(c, "read")["data"]["data"]["items"][0]["quantity"] == 3


def compact(key, **fields):
    return dict(
        dict(
            id=key,
            flow="resin",
            process="coating",
            kind="feedstock",
            exchange="external_input",
        ),
        **fields,
    )


def test_compact_grouping_keeps_decisions_and_only_reuses_the_plan_basis(tmp_path):
    c = editor(tmp_path, b"plant 14 kg\nline 14 kg\nresin 14 kg\nresidue 1 kg")
    c.spec["metadata"]["plan_fields"] = {"basis": "one panel"}
    rows = [
        compact("plant", ref="S1#L1", unit="kg", value=14, map_as="components"),
        compact(
            "line",
            ref="S1#L2",
            unit="kg",
            value=14,
            parent_id="plant",
            map_as="components",
        ),
        compact("resin", ref="S1#L3", unit="kg", value=14, parent_id="line"),
        compact(
            "residue",
            ref="S1#L4",
            unit="kg",
            value=1,
            flow="residue",
            exchange="waste_output",
        ),
    ]
    ok(c, "read")
    ok(c, "edit", items=rows)
    doc = ok(c, "read")["data"]
    recorded = doc["data"]["items"]
    assert [r["role"] for r in recorded] == ["total", "total", "component", "flow"]
    assert all(
        r["basis"] == "one panel" and r["scenario"] == "未指定" for r in recorded
    )
    assert recorded[0]["direction"] == "input" and recorded[0]["exchange"] == "external"
    assert recorded[-1]["direction"] == "output" and recorded[-1]["exchange"] == "waste"
    assert mapping_eligible(doc) == ["resin", "residue"]


def test_context_and_classification_errors_are_actionable(tmp_path):
    c = editor(tmp_path)
    c.spec["metadata"]["plan_fields"] = {"basis": "lot", "scenarios": "two shifts"}
    before = ok(c, "read")
    row = compact("in", unit="kg", ref="S1#L2", value=3)
    for fields, key in [
        ({}, "scenario"),
        (dict(role="observation"), "basis"),
        (dict(direction="output"), "direction"),
        (dict(role="flow", parent_id="other"), "parent_id"),
        (dict(role="component"), "parent_id"),
        (dict(role="component", map_as="total"), "map_as"),
    ]:
        reply = c.call("edit", items=[dict(row, **fields)])
        assert not reply["ok"] and key in reply["error"]
    missing = dict(row, scenario="early")
    del missing["exchange"]
    assert "exchange" in c.call("edit", items=[missing])["error"]
    assert ok(c, "read") == before
    ok(c, "edit", items=[dict(row, scenario="early")])
    assert ok(c, "read")["data"]["data"]["items"][0]["scenario"] == "early"


@pytest.mark.parametrize("decision", ["adopted", "rejected", "proposed"])
def test_correction_cites_both_records_and_is_not_an_extra_flow(tmp_path, decision):
    c = editor(tmp_path, b"solvent 107 kg\n", supplement=b"verified 101 kg\n")
    ok(c, "read")
    entry = compact(
        "solvent",
        flow="solvent",
        basis="shift",
        ref="S1#L1",
        value=107,
        unit="kg",
        correction=dict(ref="S2#L1", value=101, reason="certified", decision=decision),
    )
    prior = ok(c, "edit", items=[entry])
    assert prior == ok(c, "edit", items=[entry])
    [row] = ok(c, "read")["data"]["data"]["items"]
    assert row["quantity"] == (101 if decision == "adopted" else 107)
    raw, corrected = row["trace"]
    assert raw["raw"]["value"] == 107 and raw["ref"] == "s-actual#L1"
    assert raw["correction"] == dict(
        value=101, reason="certified", actor="editor", decision=decision
    )
    assert corrected["raw"]["value"] == 101 and corrected["ref"] == "s-review#L1"
    ok(
        c,
        "edit",
        path="",
        fields=dict(
            reference_flow=dict(name="lot", quantity=1, unit="lot"), coverage="complete"
        ),
    )
    assert ok(c, "deliver")["accepted"]


def test_missing_quantity_preserves_original_text_only(tmp_path):
    c = editor(tmp_path, b"dye not measured\nsolvent 0 kg\n")
    ok(c, "read")
    missing = compact(
        "dye", flow="dye", basis="shift", ref="S1#L1", missing="not measured"
    )
    zero = compact(
        "solvent", flow="solvent", basis="shift", ref="S1#L2", value=0, unit="kg"
    )
    ok(c, "edit", items=[missing, zero])
    unknown, measured = ok(c, "read")["data"]["data"]["items"]
    assert (
        unknown["state"] == "unknown"
        and unknown["quantity"] is None
        and unknown["unit"] is None
    )
    source, unsupported = unknown["trace"]
    assert (
        source["raw"] == dict(value="not measured") and source["ref"] == "s-actual#L1"
    )
    assert unsupported["origin"] == "unsupported" and "raw" not in unsupported
    assert measured["quantity"] == 0 and measured["state"] == "known"
    ok(
        c,
        "edit",
        path="",
        fields=dict(
            reference_flow=dict(name="roll", quantity=1, unit="roll"), gaps=["dye"]
        ),
    )
    assert ok(c, "deliver")["accepted"]


def test_missing_or_correction_requires_verifiable_evidence_and_atomicity(tmp_path):
    c = editor(tmp_path, b"sink 0 kg\ndye 17 kg\nsigned 16 g\n")
    before = ok(c, "read")
    for extras in [
        dict(ref="S1#L1", missing="0"),
        dict(ref="S1#L2", missing="not measured"),
        dict(ref="S1#L2", value=17, missing="dye"),
        dict(
            ref="S1#L2",
            value=17,
            correction=dict(ref="S1#L3", value=16, reason="typo", decision="adopted"),
        ),
        dict(
            ref="S1#L2",
            value=17,
            correction=dict(ref="S1#L1", value=16, reason="typo", decision="proposed"),
        ),
        dict(
            ref="S1#L2",
            value=17,
            correction=dict(ref="S2#L1", value=16, reason="typo", decision="adopted"),
        ),
    ]:
        bad = compact("dye", flow="dye", basis="shift", unit="kg", **extras)
        reply = c.call("edit", items=[item(ref="S1#L1", value=0), bad])
        assert not reply["ok"] and "id=dye" in reply["error"]
        assert ok(c, "read") == before


def test_compact_calculation_adopts_current_receipt_only(tmp_path, monkeypatch):
    from backend.lca import calculations
    from tests.test_mapping_actions import compute

    c = editor(tmp_path)
    folder = calculations.directory(c.project, "trial")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    ok(c, "read")
    ok(c, "edit", items=[item()])
    before = ok(c, "read")
    rid = compute(
        expression="x/2",
        inputs=[dict(name="x", quantity=3, unit="kg", item_id="a")],
        unit="kg",
    )
    stale = compute(
        expression="x/2",
        inputs=[dict(name="x", quantity=4, unit="kg", item_id="a")],
        unit="kg",
    )
    output = compact(
        "half", exchange="internal_output", basis="one line", calculation_id=rid
    )
    for conflict in [
        dict(calculation_id=stale),
        dict(calculation_id="calc_" + "f" * 24),
        dict(value=9),
        dict(unit="g"),
    ]:
        assert not c.call("edit", items=[dict(output, **conflict)])["ok"]
        assert ok(c, "read") == before
    ok(c, "edit", items=[output])
    record = ok(c, "read", calculation_id=rid)["calculation"]
    original, result = ok(c, "read")["data"]["data"]["items"]
    assert (
        original["quantity"] == 3
        and result["quantity"] == 1.5
        and result["unit"] == "kg"
    )
    [trace] = result["trace"]
    assert trace["origin"] == "derived" and trace["actor"] == "editor"
    for key in ("inputs", "formula", "calculation_id"):
        assert trace[key] == record[key]
    spec = deepcopy(c.spec)
    spec["agents"]["editor"]["controls"].remove("read_receipt")
    restricted = make(c.project, spec, tmp_path, "editor")
    ok(restricted, "read")
    assert (
        "calculation_id"
        not in restricted.tools["edit"]["inputSchema"]["properties"]["items"]["items"][
            "properties"
        ]
    )
    assert not restricted.call("edit", items=[output])["ok"]
