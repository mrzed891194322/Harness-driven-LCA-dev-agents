"""Synthetic mapping contracts. No live database, model or project required."""

from pathlib import Path

import pytest

from backend.lca.definitions import load_schema, validate
from backend.lca.pages import fits

SCHEMA = load_schema(
    Path(__file__).resolve().parents[2] / "harness/schemas/legacy/mapping-v2.json"
)
SOURCE = "source_220341"
META = {"source_ids": [SOURCE]}


def report(*rows, coverage="partial"):
    return dict(
        type="mapping@2",
        id="map",
        context={"database": "合成测试库"},
        coverage=coverage,
        gaps=[] if coverage == "complete" else ["地域尚未确认"],
        data={"items": list(rows)},
    )


def reading():
    return dict(
        origin="source",
        fields=["quantity"],
        actor="editor",
        ref=f"{SOURCE}#车间!C3",
        raw={"value": 120, "unit": "kWh"},
    )


def query(field):
    return dict(
        origin="tool",
        fields=[field],
        actor="search",
        ref="query_descriptors:文档电力#1",
    )


def item(state="pending", inventory_id=None):
    row = dict(
        id="M1",
        flow="用电",
        quantity=120,
        unit="kWh",
        state=state,
        reason="台账有电量，待确认地区",
        candidates=[],
        trace=[reading()],
    )
    if inventory_id is not None:
        row["inventory_id"] = inventory_id
        row["trace"] = [
            dict(
                origin="inventory",
                fields=["quantity"],
                actor="editor",
                ref=inventory_id,
            )
        ]
    if state in ("matched", "proxy"):
        row.update(
            reason="采用同地区参考过程",
            selected="P",
            candidates=[
                dict(id="P", name="合成电力", flow_id="F", unit="kWh", geography="CN")
            ],
        )
        row["trace"].append(query("selected"))
    return row


def inventory(**overrides):
    entry = dict(
        role="flow", state="known", quantity=120, unit="kWh", exchange="external"
    )
    entry.update(overrides)
    return dict(inventory_ids=["I"], mapping_ids=["I"], inventory_rows={"I": entry})


def test_mapping_fits_one_read_and_partial_keeps_the_observed_amount():
    assert fits({"ok": True, "schema": SCHEMA})
    row = item()
    assert not validate(report(row), SCHEMA, META)
    assert validate(report(row, coverage="complete"), SCHEMA, META)
    row["quantity"] = 0
    assert validate(report(row), SCHEMA, META)[0]["code"] == "adoption"


@pytest.mark.parametrize("ref", [SOURCE, SOURCE + "#  ", "S1#A3", "other#A3"])
def test_external_row_requires_bound_id_and_locator(ref):
    row = item()
    row["trace"][0]["ref"] = ref
    assert validate(report(row), SCHEMA, META)


def test_external_row_requires_reading_and_cannot_invent_an_inventory():
    row = item()
    del row["trace"][0]["raw"]
    assert validate(report(row), SCHEMA, META)
    row["trace"] = [query("state")]
    assert validate(report(row), SCHEMA, META)[0]["code"] == "reference"
    assert (
        validate(report(item(inventory_id="I")), SCHEMA, META)[0]["code"] == "reference"
    )


@pytest.mark.parametrize("state", ["matched", "proxy"])
def test_selection_requires_its_own_candidate_and_tool_basis(state):
    row = item(state)
    doc = report(row, coverage="complete")
    assert not validate(doc, SCHEMA, META)
    row["selected"] = "other"
    assert validate(doc, SCHEMA, META)[0]["code"] == "reference"
    row["selected"] = "P"
    row["candidates"].append(dict(id="P", name="重复"))
    assert validate(doc, SCHEMA, META)[0]["code"] == "duplicate"
    row["candidates"].pop()
    row["trace"].pop()
    assert validate(doc, SCHEMA, META)[0]["code"] == "evidence"


@pytest.mark.parametrize("state", ["pending", "unmatched", "excluded"])
def test_no_selected_process_on_unresolved_or_excluded_rows(state):
    row = item("matched")
    row["state"] = state
    row["trace"].append(query("state"))
    assert validate(report(row), SCHEMA, META)


@pytest.mark.parametrize("status", ["unavailable", "mismatch"])
def test_search_failure_is_not_a_negative_search_result(status):
    row = item()
    doc = report(row)
    doc["context"]["database_status"] = status
    assert not validate(doc, SCHEMA, META)
    row["state"] = "unmatched"
    row["reason"] = "在目标地区查不到对应电力"
    row["trace"].append(query("candidates"))
    assert validate(doc, SCHEMA, META)[0]["code"] == "database"
    doc["context"]["database_status"] = "available"
    assert not validate(doc, SCHEMA, META)
    assert validate(report(row, coverage="complete"), SCHEMA, META)
    row["trace"].pop()
    assert validate(doc, SCHEMA, META)[0]["code"] == "evidence"


def test_no_data_requires_an_empty_scope_gaps_and_search_evidence():
    doc = report(coverage="no_data")
    doc["gaps"] = ["仅有表头"]
    assert validate(doc, SCHEMA, META)
    doc["evidence"] = [f"{SOURCE}#车间 A1:C1，已查整表，无明细"]
    assert not validate(doc, SCHEMA, META)
    assert validate(doc, SCHEMA, inventory())
    assert validate(dict(doc, gaps=[]), SCHEMA, META)
    assert validate(dict(doc, data={"items": [item()]}), SCHEMA, META)


def test_complete_covers_each_declared_inventory_row_once():
    meta = inventory()
    meta["inventory_ids"].extend(["I2", "parameter"])
    meta["mapping_ids"].append("I2")
    meta["inventory_rows"]["I2"] = dict(state="excluded", quantity=None, unit="kWh")
    row = item("matched", "I")
    doc = report(row, coverage="complete")
    assert validate(doc, SCHEMA, meta)[0]["code"] == "coverage"
    assert not validate(report(row), SCHEMA, meta)
    second = dict(item("excluded", "I2"), id="M2", quantity=None, reason="已在上游排除")
    doc["data"]["items"].append(second)
    assert not validate(doc, SCHEMA, meta)
    doc["data"]["items"].append(dict(row, id="M3"))
    assert validate(doc, SCHEMA, meta)[0]["code"] == "duplicate"


def test_different_flow_names_can_share_a_table_but_not_double_count_a_reading():
    row = item("matched")
    other = dict(item("matched"), id="M2")
    assert validate(report(row, other), SCHEMA, META)[0]["code"] == "duplicate"
    other["flow"] = "供热"
    assert not validate(report(row, other), SCHEMA, META)
    other["flow"] = row["flow"]
    other["trace"][0]["ref"] = f"{SOURCE}#车间!C4"
    assert not validate(report(row, other), SCHEMA, META)


@pytest.mark.parametrize(
    "changes",
    [
        {"role": "parameter"},
        {"role": "observation"},
        {"exchange": "internal"},
        {"state": "unknown"},
        {"state": "not_applicable"},
        {"state": "excluded"},
    ],
)
def test_ineligible_source_never_selects_a_process(changes):
    assert (
        validate(report(item("proxy", "I")), SCHEMA, inventory(**changes))[0]["code"]
        == "mapping"
    )


def test_group_scope_and_unknown_amount_are_independent_of_candidate_discovery():
    row = item("matched", "I")
    meta = inventory()
    meta["mapping_ids"].clear()
    assert validate(report(row), SCHEMA, meta)[0]["code"] == "mapping"
    row["quantity"] = None
    meta = inventory(state="unknown", quantity=None)
    assert validate(report(row), SCHEMA, meta)
    row["state"] = "pending"
    del row["selected"]
    row["trace"][-1] = query("candidates")
    assert not validate(report(row), SCHEMA, meta)


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "120", True])
def test_bad_quantities(value):
    assert validate(report(dict(item(), quantity=value)), SCHEMA, META)


def test_conversion_is_separate_from_the_original_amount():
    row = item("matched", "I")
    meta = inventory()
    row["candidates"][0]["unit"] = "MJ"
    doc = report(row)
    assert validate(doc, SCHEMA, meta)[0]["code"] == "unit"
    row["conversion"] = dict(
        quantity=432, unit="MJ", formula="120 * 3.6", ref="单位换算表"
    )
    assert not validate(doc, SCHEMA, meta)
    row.update(quantity=432, unit="MJ")
    assert validate(doc, SCHEMA, meta)[0]["code"] == "adoption"


def test_bound_mode_requires_inventory_id_even_with_supplementary_evidence():
    meta = {**inventory(), **META}
    row = item("matched")
    assert validate(report(row), SCHEMA, meta)[0]["code"] == "reference"
    row["inventory_id"] = "I"
    assert not validate(report(row), SCHEMA, meta)
    meta["mapping_ids"].clear()
    assert validate(report(row), SCHEMA, meta)[0]["code"] == "mapping"
    del row["inventory_id"]
    assert validate(report(row), SCHEMA, meta)[0]["code"] == "reference"


def test_no_data_requires_a_bound_external_source():
    doc = report(coverage="no_data")
    for evidence in ["只看了表头", "not-selected#A1", SOURCE + "# "]:
        doc["evidence"] = [evidence]
        assert validate(doc, SCHEMA, META)[0]["code"] == "reference"


def test_derived_amount_needs_a_trace_separate_from_its_inputs():
    row = item()
    row["trace"][0]["fields"] = ["daily"]
    row["quantity"] = 240
    assert validate(report(row), SCHEMA, META)[0]["code"] == "evidence"
    row["trace"].append(
        dict(
            fields=["quantity"],
            origin="derived",
            actor="editor",
            formula="daily * 2",
            ref=SOURCE + "#车间!C3",
        )
    )
    assert not validate(report(row), SCHEMA, META)
