"""Known upstream claims stay verifiable when another requirement is missing."""

from copy import deepcopy

import pytest

from backend.lca.control import Control
from backend.lca.storage import atomic_json
from tests.test_lca_contract import SCHEMA
from tests.test_lca_workflow import doc, revise
from tests.test_mapping_actions import PRIMARY, compute, make, ok
from tests.test_text_evidence import stage

pytest_plugins = ["tests.test_mapping_actions"]


def foreground(tmp_path, payload, name="ledger.txt"):
    p, meta, _ = stage(tmp_path, payload)
    meta["sources"][0]["name"] = name
    meta.update(source_ids=["s-actual"])
    atomic_json(
        p._file(".run.json"),
        dict(run_id="trial", output="foreground", revision=0, version="v1"),
    )
    d = doc("s-actual")
    d.update(coverage="partial", gaps=["厂内回用量待查"])
    p.start("foreground", "trial--0", deepcopy(d))
    spec = dict(
        metadata=meta,
        key="foreground",
        run_id="trial",
        owner="trial--0",
        checkpoint=False,
        schema=SCHEMA,
        delivery={"by": "editor"},
        agents={"editor": {"controls": ["read", "edit", "validate", "deliver"]}},
    )
    return Control(p, spec, "editor", tmp_path), d, d["data"]["items"][0]


@pytest.mark.parametrize("partial", [True, False])
def test_check_literal_even_when_unrelated_item_is_missing(tmp_path, partial):
    c, d, row = foreground(
        tmp_path, "购电 12,345.616 MWh\n废气 15.2 t\n电量 12345.616 kWh\n".encode()
    )
    if not partial:
        d.update(coverage="complete", gaps=[])
    row.update(flow="购电", quantity=12345.616, unit="MWh")
    claim = row["trace"][0]
    claim["raw"].update(value=row["quantity"], unit=row["unit"])
    ok(c, "read")
    for loc in ("第 2 行", "行3", "L9"):
        claim["ref"] = "s-actual#" + loc
        revise(c.call, d)
        assert ok(c, "validate")["errors"][0]["code"] == "text_evidence"
        assert not c.call("deliver")["accepted"]
    claim["ref"] = "s-actual#L1"
    revise(c.call, d)
    assert ok(c, "validate")["valid"]
    assert ok(c, "deliver")["accepted"]


def test_use_raw_before_correction_and_keep_an_unknown_as_a_gap(tmp_path):
    c, d, row = foreground(tmp_path, b"sludge 17 kg\n")
    trace = row["trace"][0]
    trace.update(
        ref="s-actual#L1",
        raw=dict(value=17, unit="kg"),
        correction=dict(
            actor="editor", value=20, decision="adopted", reason="corrigendum"
        ),
    )
    unknown = dict(
        row,
        id="other",
        quantity=None,
        state="unknown",
        reason="absent",
        trace=[
            dict(
                fields=["quantity"],
                actor="editor",
                origin="unsupported",
                reason="absent",
            )
        ],
    )
    d["data"]["items"].append(unknown)
    assert not c.validate(d)
    row["quantity"] = 17
    assert c.validate(d)[0]["code"] == "adoption"
    row["quantity"] = 20
    trace["raw"]["value"] = 20
    assert c.validate(d)[0]["code"] == "text_evidence"


def test_csv_fields_never_join_as_thousands_or_split_quoted_numbers(tmp_path):
    c, d, row = foreground(
        tmp_path, b'code,qty,unit\n2,314,kg\n3,"1,216.4",kg\n', "ledger.csv"
    )
    trace = row["trace"][0]
    for line, q, accepted in [
        (2, 314, True),
        (2, 2314, False),
        (3, 1216.4, True),
        (3, 216.4, False),
    ]:
        row["quantity"] = trace["raw"]["value"] = q
        trace["ref"] = f"s-actual#L{line}"
        assert (not c.validate(d)) == accepted
    trace["ref"] = "s-actual#page 2"
    assert not c.validate(d)  # A page number isn't a physical line.


def test_foreground_calculations_recheck_raw_operands_and_receipts(
    tmp_path, monkeypatch
):
    c, d, row = foreground(tmp_path, b"raw 10 kg\nother 3 kg\n")
    folder = c.project._file("runs/trial/calculations")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))

    def use(ref):
        arg = dict(name="raw", quantity=10, unit="kg", ref=ref)
        key = compute(expression="2*raw", unit="kg", inputs=[arg])
        row["trace"] = [
            dict(
                fields=["quantity"],
                origin="derived",
                actor="editor",
                formula="2*raw",
                inputs=[arg],
                calculation_id=key,
                ref=ref,
            )
        ]

    use("s-actual#L1")
    assert not c.validate(d)
    row["quantity"] = 50
    assert c.validate(d)[0]["code"] == "calculation"
    row["quantity"] = 20
    use("s-actual#L2")
    assert c.validate(d)[0]["code"] == "text_evidence"
    del row["trace"][0]["calculation_id"]
    assert c.validate(d)[0]["code"] == "text_evidence"
    use("unselected#L1")
    assert c.validate(d)


def test_partial_mapping_cannot_charge_an_ancestor_even_across_a_held_level(
    editor, tmp_path
):
    spec = editor.spec
    spec["agents"]["editor"].update(mapping_tools="compact")
    c = make(editor.project, spec, tmp_path, "editor")
    ok(c, "read")

    def add(key, line, qty, parent=None):
        ok(
            c,
            "map_record",
            id=key,
            flow=key,
            observations=[dict(source="S1", line=line, value=qty, unit="kg")],
            reason="ledger",
            **({"parent_id": parent} if parent else {}),
        )

    def select(key):
        ok(
            c,
            "map_select",
            id=key,
            receipt=PRIMARY,
            state="matched",
            reason="units agree",
            basis_quote="@flow_name",
            boundary="clear",
            fulfillment="not_required",
        )

    add("leaf", 3, 3, "middle")
    select("leaf")
    assert not c.call("map_summary", gaps=["unrelated gap"])["ok"]
    add("all", 2, 13)
    add("middle", 5, 8, "all")
    select("all")
    assert not c.call("map_summary", gaps=["unrelated gap"])["ok"]
    ok(
        c,
        "map_defer",
        id="all",
        state="excluded",
        replace=True,
        reason="use constituents",
    )
    assert ok(c, "map_summary", gaps=["others missing"])["coverage"] == "partial"
    d = ok(c, "read")["data"]
    rows = d["data"]["items"]
    cycle = deepcopy(d)
    cycle["data"]["items"][1]["parent_id"] = "leaf"
    assert c.validate(cycle)[0]["code"] == "cycle"
    # Both preflight and delivery recheck an ordinary edit to the aggregate.
    bad = deepcopy(d)
    parent = bad["data"]["items"][1]
    parent.update(state="matched", selected="plant", adoption=rows[0]["adoption"])
    parent["trace"][1]["fields"] = ["selected"]
    revise(c.call, bad)
    assert ok(c, "validate")["errors"][0]["code"] == "duplicate"
    assert not c.call("deliver")["accepted"]
    revise(c.call, d)
    assert [r["id"] for r in ok(c, "deliver")["receipt"]["accounting"]] == ["leaf"]


def test_parent_row_and_correction_cannot_hide_stale_cross_row_value(tmp_path):
    c, d, row = foreground(tmp_path, b"leg A 20 kg\nleg B 12 kg")
    row["trace"][0]["ref"] = "s-actual#L1"
    second = deepcopy(row)
    second.update(id="part", quantity=12)
    second["trace"][0].update(ref="s-actual#L2", raw={"value": 12, "unit": "kg"})
    rows = d["data"]["items"]
    rows.append(second)
    total = dict(
        row,
        id="total",
        role="total",
        map_as="total",
        quantity=32,
        trace=[
            dict(
                origin="derived",
                fields=["quantity"],
                actor="editor",
                ref="s-actual#L1-L2",
                formula="a+b",
                inputs=[
                    dict(name=name, item_id=r["id"], quantity=r["quantity"], unit="kg")
                    for name, r in zip(("a", "b"), rows, strict=True)
                ],
            )
        ],
    )
    for r in rows:
        r.update(role="component", parent_id="total")
    rows.append(total)
    assert not c.validate(d)
    second["trace"][0]["correction"] = dict(
        value=9, actor="editor", reason="corrected", decision="adopted"
    )
    second["quantity"] = 9
    assert c.validate(d)[0]["code"] == "adoption"
    total["trace"][0]["inputs"][1]["quantity"] = 9
    total["quantity"] = 29
    assert not c.validate(d)


def test_foreground_xlsx_raw_value_must_match_bound_single_cell(tmp_path):
    from io import BytesIO

    from openpyxl import Workbook

    raw = BytesIO()
    book = Workbook()
    book.active.append([20, 36.5])
    book.save(raw)
    c, d, row = foreground(tmp_path, raw.getvalue(), "utility.xlsx")
    trace = row["trace"][0]
    trace["ref"] = "s-actual#Sheet!B1"
    assert c.validate(d)[0]["code"] == "cell_evidence"
    trace["ref"] = "s-actual#Sheet!A1"
    assert not c.validate(d)
