"""Alternate readings, corrections and manual derivations in one foreground row."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from backend.lca.definitions import validate
from tests.test_foreground_actions import derived_flow, flow_row, narrow_editor
from tests.test_mapping_actions import ok

pytest_plugins = ["tests.test_lca_workflow"]

DOCS = Path(__file__).resolve().parents[2] / "harness/tools/schema/docs"


def _summary(c, gaps=None):
    ok(
        c,
        "set_summary",
        reference_flow={"name": "batch", "quantity": 1, "unit": "kg"},
        coverage="partial" if gaps else "complete",
        gaps=gaps or [],
    )


def _row(c):
    return ok(c, "read")["data"]["data"]["items"][0]


@pytest.fixture
def editor(tmp_path):
    c = narrow_editor(tmp_path, b"first 5 kg\nsecond 3 kg\nthird 2 kg\nrate 4 kg/d\n")
    ok(c, "read")
    _summary(c)
    ok(c, "add_flows", rows=[flow_row()])
    return c


def _correct(c, **changes):
    return ok(c, "correct_item", item_id="a", reason="checked", **changes)


def test_add_candidates_choose_one_and_preserve_all_readings(editor):
    c = editor
    first = _correct(c, ref="S1#L1", value=5, decision="candidate")
    assert first["evidence_id"] == "E2" and first["selected"] == "E1"
    second = _correct(c, ref="S1#L3", value=2, decision="select")
    assert second["evidence_id"] == second["selected"] == "E3"
    assert _row(c)["quantity"] == 2
    _correct(c, selected="E2")
    row = _row(c)
    assert row["quantity"] == 5
    assert row["selection"] == dict(selected="E2", by="agent", reason="checked")
    assert [t["raw"]["value"] for t in row["trace"]] == [3, 5, 2]
    assert [t["evidence_id"] for t in row["trace"]] == ["E1", "E2", "E3"]
    assert ok(c, "validate")["valid"]
    assert c.call("deliver")["accepted"]


def test_pending_has_no_effective_amount_and_requires_partial(editor):
    c = editor
    _correct(c, ref="S1#L1", value=5, decision="pending")
    row = _row(c)
    assert row["state"] == "unknown" and row["quantity"] is None
    assert row["selection"]["selected"] is None
    assert not c.call("validate")["valid"]
    _summary(c, ["conflicting weights"])
    assert ok(c, "validate")["valid"]
    _correct(c, selected="E1")
    assert _row(c)["quantity"] == 3 and "reason" not in _row(c)
    _summary(c)
    assert ok(c, "validate")["valid"]
    _correct(c, selected=None)
    assert _row(c)["quantity"] is None


def test_continuous_corrections_preserve_the_original_and_every_citation(editor):
    c = editor
    _correct(c, ref="S1#L1", value=5, decision="adopted")
    _correct(c, ref="S1#L3", value=2, decision="adopted")
    row = _row(c)
    assert row["quantity"] == row["trace"][0]["correction"]["value"] == 2
    assert [t["ref"].split("#")[1] for t in row["trace"]] == ["L2", "L1", "L3"]
    _correct(c, selected="E2")
    assert _row(c)["quantity"] == 5
    _correct(c, selected="E1")
    assert _row(c)["quantity"] == 3
    assert ok(c, "validate")["valid"]


@pytest.mark.parametrize("decision", ["proposed", "rejected"])
def test_unadopted_corrections_keep_the_existing_reading(editor, decision):
    _correct(editor, ref="S1#L3", value=2, decision=decision)
    assert _row(editor)["quantity"] == 3
    assert _row(editor)["selection"]["selected"] == "E1"
    _correct(editor, selected="E2")
    assert _row(editor)["trace"][0]["correction"]["decision"] == "adopted"


def test_wrong_selection_repetition_bad_units_and_forgery_fail_atomically(editor):
    c = editor
    _correct(c, ref="S1#L1", value=5, decision="candidate")
    old = ok(c, "read")
    for fields in (
        dict(selected="E3"),
        dict(selected="E2", by="user"),
        dict(selected="E2", decision="select"),
        dict(decision="candidate", ref="S1#L1", value=5),
        dict(decision="candidate", ref="S1#L3", value=999),
        dict(decision="candidate", ref="S1#L4", value=4),
        dict(decision="candidate", ref="S2#L1", value=5),
    ):
        assert not c.call("correct_item", item_id="a", reason="check", **fields)["ok"]
        assert ok(c, "read") == old
    for mode in ("fake_user", "quantity", "unit", "missing", "duplicate", "extra"):
        doc = deepcopy(old["data"])
        row = doc["data"]["items"][0]
        if mode == "fake_user":
            row["selection"]["by"] = "user"
        elif mode == "quantity":
            row["quantity"] = 5
        elif mode == "unit":
            row["trace"][1]["raw"]["unit"] = "kWh"
        elif mode == "missing":
            del row["selection"]
        elif mode == "duplicate":
            row["trace"][1]["evidence_id"] = "E1"
        elif mode == "extra":
            row["trace"].append(
                dict(origin="assumption", actor="x", fields=["quantity"], reason="Y")
            )
        assert validate(doc, c.spec["schema"], c.spec["metadata"]), mode


def test_user_decision_requires_matching_plan_and_carries_forward(editor):
    c = editor
    _correct(c, ref="S1#L1", value=5, decision="candidate")
    metadata = c.spec["metadata"]
    metadata["requested_selections"] = {"a": "E2"}
    assert not c.call("validate")["valid"]
    assert not c.call("correct_item", item_id="a", selected="E1", reason="ignore")["ok"]
    _correct(c, selected="E2")
    assert _row(c)["selection"]["by"] == "user"
    metadata["inherited_selections"] = metadata.pop("requested_selections")
    assert ok(c, "validate")["valid"]
    assert not c.call("remove_item", item_id="a")["ok"]
    _correct(c, ref="S1#L3", value=2, decision="candidate")
    assert _row(c)["selection"]["selected"] == "E2"
    metadata["requested_selections"] = {"a": "E1"}
    _correct(c, selected="E1")
    assert _row(c)["quantity"] == 3
    assert ok(c, "validate")["valid"]


def test_inherited_candidate_cannot_be_rebound_or_silently_removed(editor):
    c = editor
    _correct(c, ref="S1#L1", value=5, decision="candidate")
    previous = _row(c)
    metadata = c.spec["metadata"]
    metadata["selection_sources"] = {
        "a": {
            t["evidence_id"]: {"ref": t["ref"], "raw": t["raw"]}
            for t in previous["trace"]
        }
    }
    assert not c.call("remove_item", item_id="a")["ok"]
    doc = ok(c, "read")["data"]
    row = doc["data"]["items"][0]
    row["trace"][1].update(ref="s-actual#L3", raw={"value": 2, "unit": "kg"})
    assert validate(doc, c.spec["schema"], metadata)[0]["code"] == "selection"
    changed = deepcopy(previous)
    changed["trace"][1]["evidence_id"] = "E9"
    with pytest.raises(ValueError, match="原值"):
        c.project.edit(
            c.spec["key"],
            c.spec["owner"],
            c.revision,
            [dict(op="replace", path="/data/items/0", value=changed)],
            item_id="a",
            edit_schema=c.spec["schema"],
        )
    assert _row(c) == previous


def test_switching_source_refuses_stale_downstream_inputs(editor):
    c = editor
    _correct(c, ref="S1#L1", value=5, decision="candidate")
    ok(c, "add_derived_flow", **derived_flow())
    before = ok(c, "read")
    assert not c.call("correct_item", item_id="a", selected="E2", reason="check")["ok"]
    assert ok(c, "read") == before


def test_rate_candidates_keep_their_time_basis_and_allow_independent_equal_values(
    tmp_path,
):
    c = narrow_editor(tmp_path, b"water 3 kg/d\nwater 3 kg/d\nwater 3 kg\nheat 3 kWh\n")
    ok(c, "read")
    _summary(c)
    ok(c, "add_observations", rows=[flow_row(basis="day", unit="kg/d")])
    _correct(c, ref="S1#L1", value=3, decision="select")
    assert _row(c)["selection"]["selected"] == "E2"
    assert not c.call(
        "correct_item",
        item_id="a",
        ref="S1#L3",
        value=3,
        reason="check",
        decision="select",
    )["ok"]
    ok(c, "add_flows", rows=[flow_row(id="other", ref="S1#L3")])
    assert not c.call(
        "correct_item",
        item_id="other",
        ref="S1#L4",
        value=3,
        reason="check",
        decision="select",
    )["ok"]
    assert ok(c, "validate")["valid"]


def test_legacy_correction_gains_ids_without_rewriting_raw_values(tmp_path):
    from tests.test_foreground_items import editor as legacy_editor
    from tests.test_foreground_items import item
    from tests.test_mapping_actions import make

    old = legacy_editor(tmp_path)
    ok(old, "read")
    correction = dict(ref="S1#L3", value=2, reason="typo", decision="adopted")
    ok(old, "edit", items=[item(correction=correction)])
    old.spec["agents"]["editor"]["controls"].append("correct_item")
    c = make(old.project, old.spec, tmp_path, old.actor)
    ok(c, "read")
    _correct(c, ref="S1#L1", value=5, decision="candidate")
    row = _row(c)
    assert row["quantity"] == 2
    assert row["selection"]["selected"] == "E2"
    assert [t["raw"]["value"] for t in row["trace"]] == [3, 2, 5]


@pytest.mark.parametrize("suffix", ["flow", "parameter", "observation"])
def test_manual_examples_expand_nested_short_refs_and_reject_unused_inputs(
    tmp_path, suffix
):
    c = narrow_editor(tmp_path, b"x\ny\nz\n4 kg/d\n6 h\n3 kg\n5 kg\n")
    ok(c, "read")
    _summary(c)
    action = "add_derived_" + suffix
    guide = (DOCS / f"{action}.md").read_text(encoding="utf-8")
    args = json.loads(guide.split("```json")[1].split("```")[0])
    before = ok(c, "read")
    bad = dict(args, formula="10+2", quantity=12)
    assert "变量名" in c.call(action, **bad)["error"]
    bad = deepcopy(args)
    bad["inputs"][0]["ref"] = "S9#L1"
    assert not c.call(action, **bad)["ok"]
    assert ok(c, "read") == before
    ok(c, action, **args)
    trace = _row(c)["trace"][0]
    sid = c.spec["sources"][0]["id"] + "#"
    assert trace["ref"].startswith(sid)
    assert all(t["ref"].startswith(sid) for t in trace["inputs"])
    assert c.call("deliver")["accepted"]


def test_multiple_revisions_bind_the_requested_reading_and_leave_history_immutable(
    root,
):
    from tests.test_lca_workflow import URL, client, execute, plan, upload
    from tests.test_revision import _deliver_parent

    api, original, v1 = _deliver_parent(root)
    second = upload(api, b"21 kg sludge", "second.txt")
    third = upload(api, b"22 kg sludge", "third.txt")

    def saved(version):
        return api.get(URL + f"/history/foreground/{version}").json()["data"]["items"][
            0
        ]

    def apply(base, sources, *, selected=None, correction=None):
        def revise(_name, _prompt, call):
            row = call("read")["data"]["data"]["items"][0]
            if correction:
                result = call(
                    "correct_item",
                    item_id="I17",
                    reason="new source",
                    ref=correction[0] + "#L1",
                    value=correction[1],
                    decision="adopted",
                )
                assert result["ok"], result
            elif selected:
                assert not call("validate")["valid"]
                result = call(
                    "correct_item", item_id="I17", selected=selected, reason="requested"
                )
                assert result["ok"], result
            else:
                assert row["selection"]["by"] == "user"
            assert call("deliver")["accepted"]

        entry = (
            dict(item_id="I17", evidence_id=selected)
            if selected
            else dict(item_id="I17", request="check")
        )
        request = plan(*sources, mode="revise", base=base, revisions=[entry])
        state = execute(client(root, revise), request)
        assert state["status"] == "committed", state
        return state["version"]

    v2 = apply(v1, [original, second], correction=(second, 21))
    sources = [original, second, third]
    v3 = apply(v2, sources, correction=(third, 22))
    bad = plan(
        *sources,
        mode="revise",
        base=v3,
        revisions=[dict(item_id="I17", evidence_id="E4")],
    )
    assert not api.post(URL + "/preview", json=bad).is_success
    v4 = apply(v3, sources, selected="E1")
    v5 = apply(v4, sources)
    assert [saved(v)["quantity"] for v in (v1, v2, v3, v4, v5)] == [20, 21, 22, 20, 20]
    assert "selection" not in saved(v1)
    assert len(saved(v2)["trace"]) == 2
    assert saved(v3)["selection"]["by"] == "agent"
    assert saved(v5)["selection"]["by"] == "user"
    assert [t["ref"] for t in saved(v5)["trace"]] == [f"{sid}#L1" for sid in sources]
