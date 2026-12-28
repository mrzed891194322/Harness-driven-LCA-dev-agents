"""Project file invariants, independent of any model and database."""

from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import pytest

from backend.lca import storage
from backend.lca.storage import Project, load_json

KEY = "foreground"
INITIAL = {
    "data": {
        "items": [{"id": "I17", "quantity": "20 kg"}, {"id": "I18", "quantity": 10}]
    }
}
CORRECT = [
    {"op": "replace", "path": "/data/items/0/quantity", "value": 20},
    {"op": "add", "path": "/data/items/0/unit", "value": "kg"},
]


def valid(_):
    return []


def test_handoff_reuses_file_and_rejection_is_not_a_receipt(tmp_path):
    p = Project(tmp_path, "工业案例")
    p.start(KEY, "r--0", INITIAL)
    draft = p.path / "current/foreground.json"
    ino = draft.stat().st_ino
    rev = p.read(KEY)["revision"]
    with pytest.raises(ValueError, match="checkpoint"):
        p.start(KEY, "r--1", None)
    cp = p.deliver(KEY, "r--0", rev, valid, checkpoint=True)
    assert p.checkpoint("r--0") == INITIAL and cp["checkpoint"]
    assert p.history(KEY) == []
    p.start(KEY, "r--1", None)
    assert p.owner(KEY) == "r--1" and draft.stat().st_ino == ino
    with pytest.raises(ValueError):
        p.edit(KEY, "r--0", rev, CORRECT, "retired worker")
    errors = [{"path": "/data/items/0/quantity", "expected": "number"}]
    assert p.deliver(KEY, "r--1", rev, lambda _: errors) == {
        "accepted": False,
        "errors": errors,
    }
    assert not p.receipt("r--1") and load_json(draft) == INITIAL
    result = p.edit(KEY, "r--1", rev, CORRECT, "B")
    p.start(KEY, "r--1", None)
    assert p.read(KEY) == result
    assert p.checkpoint("r--0") == INITIAL
    with pytest.raises(ValueError, match="stale"):
        p.deliver(KEY, "r--1", rev, valid)
    receipt = p.deliver(KEY, "r--1", result["revision"], valid)
    assert p.version(KEY, receipt["version"]) == load_json(draft) == result["data"]
    assert receipt["changes"]["added"] == ["I17", "I18"]
    assert p.history(KEY) == [receipt]
    with pytest.raises(ValueError, match="no longer"):
        p.edit(KEY, "r--1", result["revision"], CORRECT)
    assert p.receipt("r--0") == cp
    audit = load_json(p.path / "records/r--1/edits/2.json")
    assert audit["actor"] == "B" and audit["changes"] == CORRECT


def test_revision_from_specified_parent_and_unsubmitted_backup(tmp_path):
    p = Project(tmp_path, "p")
    p.start(KEY, "a", INITIAL)
    p.deliver(KEY, "a", p.read(KEY)["revision"], valid)
    p.start(KEY, "b", p.version(KEY, "v1"), parent="v1")
    edited = p.edit(
        KEY,
        "b",
        p.read(KEY)["revision"],
        CORRECT
        + [
            {"op": "remove", "path": "/data/items/1"},
            {"op": "add", "path": "/data/items/-", "value": {"id": "I19"}},
        ],
    )
    receipt = p.deliver(KEY, "b", edited["revision"], valid, metadata={"source": "F1"})
    assert receipt["changes"] == {
        "added": ["I19"],
        "changed": ["I17"],
        "removed": ["I18"],
    }
    assert receipt["parent"] == "v1" and receipt["metadata"]["source"] == "F1"
    p.start(KEY, "c", p.version(KEY, "v1"), parent="v1")
    assert p.read(KEY)["data"] == INITIAL
    p.start(KEY, "d", {})
    assert p.checkpoint("c") == INITIAL and not p.receipt("c")
    with pytest.raises(ValueError, match="obsolete"):
        p.start(KEY, "c", INITIAL)
    assert [r["version"] for r in p.history(KEY)] == ["v2", "v1"]
    assert p.version(KEY, "v1") == INITIAL


def test_external_mapping_inputs_do_not_replace_working_inventory(tmp_path):
    p = Project(tmp_path, "p")
    p.start(KEY, "first", INITIAL)
    other = {"data": {"items": [{"id": "text"}, {"id": "sheet"}, {"id": "slide"}]}}
    p.start("input-r", "r--0", other)
    rev = p.read("input-r")["revision"]
    p.deliver("input-r", "r--0", rev, valid, checkpoint=True)
    p.start("mapping", "r--1", {})
    assert (
        load_json(p.path / "inputs/r/foreground.json") == p.checkpoint("r--0") == other
    )
    assert p.history("input-r") == []
    assert p.read(KEY)["data"] == INITIAL


def test_crash_before_success_receipt_recovers_exactly_once(tmp_path, monkeypatch):
    p = Project(tmp_path, "p")
    p.start(KEY, "a", INITIAL)
    rev = p.read(KEY)["revision"]
    real = storage.atomic_json

    def broken(path, value):
        if path.name == "receipt.json":
            raise OSError("interrupted receipt")
        real(path, value)

    with monkeypatch.context() as mp:
        mp.setattr(storage, "atomic_json", broken)
        with pytest.raises(OSError, match="interrupted receipt"):
            p.deliver(KEY, "a", rev, valid)
        assert not (p.path / "records/a/receipt.json").exists()
    resumed = Project(tmp_path, "p")
    receipt = resumed.deliver(KEY, "a", rev, lambda _: pytest.fail("validated twice"))
    assert resumed.history(KEY) == [receipt]
    assert resumed.receipt("a") == receipt
    assert resumed.version(KEY, "v1") == INITIAL


def _competing_edit(root: Path, revision: int):
    try:
        Project(root, "p").edit(KEY, "a", revision, CORRECT)
        return "ok"
    except ValueError as exc:
        return str(exc)


def test_two_processes_cannot_overwrite_each_other(tmp_path):
    p = Project(tmp_path, "p")
    p.start(KEY, "a", INITIAL)
    rev = p.read(KEY)["revision"]
    with ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn")) as ex:
        results = list(ex.map(_competing_edit, [tmp_path] * 2, [rev] * 2))
    assert results.count("ok") == 1
    assert sum(x.startswith("stale") for x in results) == 1
    assert p.read(KEY)["revision"] == rev + 1


def test_patch_is_atomic_and_root_replace_supported(tmp_path):
    p = Project(tmp_path, "p")
    p.start(KEY, "a", INITIAL)
    rev = p.read(KEY)["revision"]
    for change in [
        {"op": "remove", "path": "/does-not-exist"},
        {"op": "move", "path": "/a", "from": "/b"},
        {"op": "replace", "path": "", "value": []},
        {"op": "add", "path": "/x", "value": float("nan")},
    ]:
        with pytest.raises(ValueError):
            p.edit(KEY, "a", rev, [*CORRECT, change])
        assert p.read(KEY) == {"revision": rev, "data": INITIAL}
    assert p.edit(
        KEY, "a", rev, [{"op": "replace", "path": "", "value": {"custom": True}}]
    )["data"] == {"custom": True}


def test_paths_are_bound_and_tampering_detected(tmp_path):
    p = Project(tmp_path, "p")
    for bad in (
        "",
        ".",
        "..",
        "/absolute",
        "../other",
        "dir/file",
        "dir\\file",
        "a\x00b",
    ):
        with pytest.raises(ValueError):
            Project(tmp_path, bad)
        with pytest.raises(ValueError):
            p.start(bad, "a", INITIAL)
    with pytest.raises(ValueError):
        p.start("input-..", "a", INITIAL)
    (p.path / "current").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="unsafe"):
        p.start(KEY, "a", INITIAL)
    (p.path / "current").unlink()
    p.start(KEY, "a", INITIAL)
    rev = p.read(KEY)["revision"]
    (p.path / "current/foreground.json").write_text("{}")
    with pytest.raises(ValueError, match="outside"):
        p.deliver(KEY, "a", rev, valid)
    assert p.receipt("a") is None
