"""Offline ownership checks, including a worker lost between two durable writes."""

from uuid import uuid4

import pytest

from backend.lca import openlca_ledger as ledger
from backend.lca import storage, workspace
from backend.lca.storage import Project, atomic_json, load_json
from harness.tools.shared.control_openlca.category import locked_category


def _build(archive, run_id, count=3):
    obj = dict(kind="Flow", id=str(uuid4()), name="Product", category=locked_category())
    phases = ["intent", "created", "verified"][:count]
    return dict(
        project_id=archive.path.name,
        owner=f"{run_id}--0",
        category=locked_category(),
        status="verified" if count == 3 else "writing",
        database="Label only",
        events=[dict(**obj, phase=phase) for phase in phases],
    )


def _stage(root, archive, run_id):
    task = dict(output="foreground", sources=[], schemas={})
    return workspace.stage(root, archive, task, run_id)


def test_previous_intent_survives_interruption_and_next_project_run(tmp_path):
    archive, other = Project(tmp_path, "one"), Project(tmp_path, "two")
    ledger.sync(other, "old", _build(other, "old"))
    unrelated = other._file("openLCA.json").read_bytes()
    work = _stage(tmp_path, archive, "old")
    log = _build(archive, "old", count=2)
    ledger.sync(archive, "old", dict(log, events=log["events"][:1]))
    # Worker stopped after the database returned an ID, before the host mirrored it.
    atomic_json(work._file("records/old--0/build.json"), log)
    _stage(tmp_path, archive, "different")
    assert not work._file("records/old--0/build.json").exists()
    assert load_json(archive._file("records/old--0/build.json")) == log
    new = dict(_build(archive, "rebuild"), parent="v1")
    ledger.sync(archive, "rebuild", new)
    view = ledger.preview(archive)
    assert view["allowed"] is False and "old:check_required" in view["blockers"]
    assert view["runs"]["old"]["objects"][0]["readback_verified"] is False
    assert view["runs"]["rebuild"]["parent"] == "v1"
    assert view["runs"]["rebuild"]["objects"][0]["readback_verified"] is True
    assert other._file("openLCA.json").read_bytes() == unrelated
    with pytest.raises(ValueError, match="不匹配"):
        ledger.sync(other, "rebuild", new)
    with pytest.raises(ValueError, match="长期档案"):
        ledger.preview(work)


def test_legacy_records_remain_unverified_and_references_are_excluded(tmp_path):
    archive = Project(tmp_path, "one")
    sid = str(uuid4())
    old = dict(kind="ProductSystem", name="Plant")
    raw = dict(
        owner="legacy--0",
        events=[
            dict(**old, phase="intent", id=None),
            dict(**old, phase="created", id=sid),
        ],
        status="verified",
        product_system=dict(
            exchanges=[dict(flow_id="background", provider_id="elsewhere")]
        ),
    )
    atomic_json(archive._file("records/legacy--0/build.json"), raw)
    ledger.sync(archive, "next", _build(archive, "next"))
    view = ledger.preview(archive)
    objects = view["runs"]["legacy"]["objects"]
    assert [o["id"] for o in objects] == [sid]
    assert not objects[0]["readback_verified"] and not view["allowed"]
    assert "legacy:check_required" in view["blockers"]
    assert "legacy:category_mismatch" in view["blockers"]


def test_matching_label_and_category_do_not_authorize_deletion(tmp_path, monkeypatch):
    archive = Project(tmp_path, "one")
    log = _build(archive, "first")
    ledger.sync(archive, "first", log)
    view = ledger.preview(archive)
    assert not view["allowed"]
    assert {"database_identity_unknown", "inbound_references_unknown"} <= set(
        view["blockers"]
    )
    monkeypatch.setattr(ledger, "locked_category", lambda: "another category")
    assert "first:category_mismatch" in ledger.preview(archive)["blockers"]
    with pytest.raises(ValueError, match="覆盖"):
        ledger.sync(archive, "first", _build(archive, "first"))
    assert load_json(archive._file("records/first--0/build.json")) == log


@pytest.mark.parametrize("edit", ["foreign", "inject", "omit", "raw"])
def test_invalid_index_fails_closed(tmp_path, edit):
    archive = Project(tmp_path, "one")
    log = _build(archive, "trial")
    ledger.sync(archive, "trial", log)
    path = archive._file("openLCA.json")
    index = load_json(path)
    if edit == "foreign":
        index["project_id"] = "other"
    elif edit == "inject":
        index["runs"]["trial"]["objects"][0]["id"] = "background"
    elif edit == "omit":
        index["runs"].clear()
    else:
        atomic_json(
            archive._file("records/trial--0/build.json"), dict(log, database="changed")
        )
    atomic_json(path, index)
    with pytest.raises(ValueError, match="openLCA"):
        ledger.preview(archive)
    with pytest.raises(ValueError, match="openLCA"):
        ledger.sync(archive, "trial", log)
    assert load_json(path) == index


def test_interrupted_archive_transaction_restores_the_pair(tmp_path, monkeypatch):
    archive = Project(tmp_path, "one")
    log = _build(archive, "trial", count=1)

    def interrupted(path, data):
        if path.name == "openLCA.json":
            raise OSError("interrupt")
        atomic_json(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "atomic_json", interrupted)
        with pytest.raises(OSError, match="interrupt"):
            ledger.sync(archive, "trial", log)
    view = ledger.preview(archive)
    entry = view["runs"]["trial"]
    assert (
        not entry["objects"]
        and entry["pending_intents"][0]["id"] == log["events"][0]["id"]
    )
    assert load_json(archive._file("records/trial--0/build.json")) == log
    assert not archive._file(".pending.json").exists()


@pytest.mark.parametrize("first", ["legacy", "target", "root"])
def test_server_assigned_product_system_id_verifies_in_ledger(tmp_path, first):
    archive = Project(tmp_path, "one")
    sid = str(uuid4())
    cat = locked_category()
    item = dict(kind="ProductSystem", name="Plant", category=cat)
    observed = cat if first == "target" else None
    events = [
        dict(item, id=None, phase="intent"),
        dict(item, id=sid, phase="created"),
    ]
    if first != "legacy":
        events.append(
            dict(item, id=sid, phase="first_read", observed_category=observed)
        )
    events.append(dict(item, id=sid, phase="verified"))
    log = dict(
        project_id="one",
        owner="srv--0",
        category=cat,
        status="verified",
        database="U-lib",
        events=events,
    )
    ledger.sync(archive, "srv", log)
    view = ledger.preview(archive)
    entry = view["runs"]["srv"]
    assert not entry["pending_intents"]
    assert len(entry["objects"]) == 1
    assert entry["objects"][0]["id"] == sid
    assert entry["objects"][0]["readback_verified"] is True
    assert ("srv:first_category_mismatch" in view["blockers"]) == (first == "root")
    if first == "legacy":
        assert "first_category" not in entry["objects"][0]
    else:
        assert entry["objects"][0]["first_category"] == observed
    assert "srv:check_required" not in view["blockers"]
    assert "srv:category_mismatch" not in view["blockers"]
