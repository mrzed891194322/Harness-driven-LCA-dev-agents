"""Direct readings use the normal foreground draft, permissions and release checks."""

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


def editor(tmp_path, raw=b"batch 5 kg\nA 3 kg\nB 2 kg\nrate 4 kg/d\ncount 6\n"):
    project, metadata, source = stage(tmp_path, raw)
    metadata["source_ids"] = [source["id"]]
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
        sources=[source],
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
