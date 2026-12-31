"""A finalized study is enough to revise a model after losing the working database objects."""

import hashlib

import pytest

from backend.lca import mapping_receipts, model_contract, runner, workspace
from backend.lca.control import Control
from backend.lca.planning import Plan, resolve
from backend.lca.storage import atomic_json, load_json
from harness.tools.shared.control_openlca import provider
from tests.test_mapping_actions import ok
from tests.test_model_node import ROOT, prepare

pytest_plugins = ["tests.test_model_node"]


def test_new_model_from_archived_recipe_without_live_foreground(
    task, tmp_path, monkeypatch
):
    c, db, old_rid, archive = task
    prepare(task)
    ok(c, "build_model")
    assert ok(c, "deliver")["accepted"]
    workspace.publish(c.project, archive, "trial", 1)
    parent = archive.version("model", "v1")
    objects = {obj.id for obj in db.writes}
    background = {k: v for k, v in db.entities.items() if k not in objects}
    db.entities = background.copy()
    db.writes.clear()

    folder = archive.path / "sources" / "supplement"
    raw = b"finish 7 kWh"
    atomic_json(
        folder / "info.json",
        dict(
            id="supplement",
            name="second.txt",
            note="",
            sha256=hashlib.sha256(raw).hexdigest(),
            size=len(raw),
        ),
    )
    (folder / "raw").write_bytes(raw)

    # Another workflow took over the scratch area. No IPC call is allowed on restore.
    workspace.stage(
        tmp_path,
        archive,
        {"output": "foreground", "sources": [], "schemas": {}},
        "intervening",
    )

    def forbidden(*a, **kw):
        raise AssertionError("unexpected database access")

    with monkeypatch.context() as guards:
        guards.setattr(db, "rpc_call", forbidden)
        revised = resolve(
            ROOT,
            archive,
            Plan(
                workflow="model",
                mode="revise",
                base="v1",
                source_ids=["meter", "supplement"],
                revisions=[
                    {
                        "item_id": "f-power",
                        "request": "Use the supplemental meter reading.",
                    }
                ],
            ),
        )
        notes = revised["revision_notes"]["content"]
        assert db.power["provider"] in notes and "p-power, f-power" in notes
        assert [s["id"] for s in revised["sources"]] == ["meter", "supplement"]
        p = workspace.stage(tmp_path, archive, revised, "second")
        spec, initial = runner._spec(p, revised, dict(id="second"))
        assert (
            initial["processes"] == parent["processes"]
            and initial["links"] == parent["links"]
        )
        assert initial["reference_flow"] == parent["reference_flow"]
        assert not set(initial).intersection(model_contract.RESULT_FIELDS)
        assert initial["context"]["database_status"] == "unknown"
        assert all(row["state"] == "pending" for row in initial["data"]["items"])
        assert old_rid not in str(initial)
        assert not any(uid in str(initial) for uid in objects)
        p.start("model", spec["owner"], initial, parent="v1")
        control = Control(p, spec, "editor", tmp_path / "second-turn")
        ok(control, "read")
        assert not control.call("build_model")["ok"]
        assert not control.call(
            "map_select",
            id="f-power",
            receipt=old_rid,
            state="matched",
            reason="old",
            basis_quote="@flow_name",
            boundary="clear",
            fulfillment="not_required",
        )["ok"]
        ok(
            control,
            "map_record",
            id="f-power",
            process="f",
            flow="power",
            reason="revised meter",
            replace=True,
            observations=[dict(source="S2", line=1, value=7, unit="kWh")],
        )
        assert not db.writes

    folder = mapping_receipts.directory(p, "second")
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HARNESS_PROVIDER_DIR", str(folder))
    new = provider.with_receipt(provider.inspect_provider)(
        "localhost", 1, db.power["provider"], db.power["flow_id"], ""
    )
    ok(
        control,
        "map_select",
        ids=["p-power", "f-power"],
        receipt=new["provider_receipt_id"],
        state="matched",
        reason="plant meter",
        basis_quote="@flow_name",
        boundary="clear",
        fulfillment="not_required",
    )
    ok(control, "map_summary")
    ok(control, "read")
    ok(control, "build_model")
    assert ok(control, "deliver")["accepted"]
    workspace.publish(p, archive, "second", 1)
    child = archive.version("model", "v2")
    assert archive.version("model", "v1") == parent
    assert (
        parent["impacts"][0]["quantity"] == 15 and child["impacts"][0]["quantity"] == 17
    )
    assert child["product_system"] != parent["product_system"]
    assert not objects.intersection(db.entities)
    assert all(db.entities[k] is v for k, v in background.items())
    assert archive.receipt("second--0")["parent"] == "v1"
    ledger = load_json(archive._file("openLCA.json"))["runs"]
    assert ledger["second"]["parent"] == "v1"
    assert {r["id"] for r in ledger["second"]["objects"]} == {
        obj.id for obj in db.writes
    }


def test_revision_checks_originals_and_preserves_manual_gaps(task, tmp_path):
    c = prepare(task, missing=True)
    ok(c, "map_summary", gaps=["unconfirmed allocation"])
    ok(c, "read")
    assert ok(c, "deliver")["accepted"]
    archive = task[3]
    workspace.publish(c.project, archive, "trial", 1)
    plan = Plan(
        workflow="model",
        mode="revise",
        base="v1",
        fields={"database": "Other"},
        notes="Review",
    )
    draft = resolve(ROOT, archive, plan)["parent_draft"]
    assert draft["context"]["database"] == "Other"
    assert "unconfirmed allocation" in draft["gaps"]
    assert draft["coverage"] == "partial"
    with pytest.raises(ValueError, match="meter"):
        resolve(ROOT, archive, plan.model_copy(update={"source_ids": []}))
    archive._file("sources/meter/raw").write_bytes(b"replaced")
    with pytest.raises(ValueError, match="已变化"):
        resolve(ROOT, archive, plan)
