"""Offline scratch text is scoped to one live node and never becomes a receipt."""

import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.lca import shared_notes as notes
from backend.lca import workspace
from backend.lca.pages import fits
from backend.lca.storage import Project


def start(root, project_id="sandbox", run="trial"):
    archive = Project(root, project_id)
    task = dict(
        output="ledger", plan={"base": None}, schemas={}, inventory=None, sources=[]
    )
    work = workspace.stage(root, archive, task, run)
    spec = dict(project_id=project_id, run_id=run, owner=f"{run}--0", key="ledger")
    work.start(spec["key"], spec["owner"], {"value": 25})
    return work, spec


@pytest.fixture
def node(tmp_path):
    return start(tmp_path)


def test_pages_keep_complete_handoff_without_model_receipt_truncation(node):
    msg = '候选\n"长文本"😀' * 7000 + "保留末尾。"
    result = notes.handoff(*node, "catalog", msg)
    key = result["note_id"]
    assert re.fullmatch(notes.ID_PATTERN, key)
    assert f'shared_read(note_id="{key}")' in result["message"]
    assert "保留末尾" not in result["message"] and fits(result)
    assert "候选" not in notes.read(*node)["notes"][0]["name"]
    offset = 0
    pieces = []
    while True:
        chunk = notes.read(*node, note_id=key, offset=offset, limit=64000)
        assert fits(chunk) and chunk["author"] == "catalog"
        assert chunk["total"] == len(msg) == chunk["size"]
        pieces.append(chunk["text"])
        if not chunk["has_more"]:
            assert chunk["next_offset"] is None
            break
        offset = chunk["next_offset"]
    assert len(pieces) > 1 and "".join(pieces) == msg


def test_team_list_and_immutable_versions(node):
    work, spec = node
    assert notes.read(*node)["notes"] == []
    before = work.read(spec["key"])
    a = notes.write(*node, "reader", name="采购量.csv", text="mass,25")
    with pytest.raises(ValueError, match="另存"):
        notes.write(*node, "author", name="采购量.CSV", text="mass,10")
    b = notes.write(*node, "author", name="采购量-2.csv", text="mass,10")
    first = notes.read(*node, limit=1)
    second = notes.read(*node, offset=first["next_offset"])
    assert first["notes"][0]["note_id"] == a["note_id"]
    assert first["has_more"] and not second["has_more"]
    assert second["notes"][0]["note_id"] == b["note_id"]
    assert "text" not in first["notes"][0]
    assert notes.read(*node, note_id=a["note_id"])["text"] == "mass,25"
    assert notes.read(*node, note_id=b["note_id"])["text"] == "mass,10"
    assert work.read(spec["key"]) == before


def test_isolation_and_no_archive_on_delivery(tmp_path, node):
    work, spec = node
    other = start(tmp_path, "second")
    note = notes.write(*node, "author", name="work.py", text="raise RuntimeError()")
    other_note = notes.write(*other, "author", name="work.py", text="export")
    with pytest.raises(ValueError):
        notes.read(*other, note_id=note["note_id"])
    with pytest.raises(ValueError):
        notes.read(work, {**spec, "owner": "trial--1"})
    with pytest.raises(ValueError):
        notes.read(work, other[1])
    archive = Project(tmp_path, spec["project_id"])
    with pytest.raises(ValueError):
        notes.write(archive, spec, "writer", name="bad.txt", text="bad")
    rev = work.read(spec["key"])["revision"]
    work.deliver(spec["key"], spec["owner"], rev, lambda _: [{"error": "missing"}])
    assert notes.read(*node, note_id=note["note_id"])["text"] == "raise RuntimeError()"
    work.deliver(spec["key"], spec["owner"], rev, lambda _: [])
    with pytest.raises(ValueError):
        notes.read(*node)
    workspace.publish(work, archive, spec["run_id"], 1)
    assert not (archive.path / "tmp").exists()
    assert archive.version("ledger", "v1") == {"value": 25}
    assert all(
        note["note_id"] not in p.read_text(encoding="utf8")
        for p in archive.path.rglob("*.json")
    )
    new = start(tmp_path, run="next")
    assert notes.read(*new)["notes"] == [] and not (work.path / "tmp").exists()
    with pytest.raises(ValueError):
        notes.write(*node, "reader", name="stale", text="ignored")
    assert notes.read(*other, note_id=other_note["note_id"])["text"] == "export"


def test_bounds(node, monkeypatch):
    for bad in ["", "../work", "a/b", "C:\\dir", ".local", "x\n", "x" * 81]:
        with pytest.raises(ValueError):
            notes.write(*node, "reader", name=bad, text="x")
        with pytest.raises(ValueError):
            notes.read(*node, note_id=bad)
    for bad in ["x" * 64001, "  ", "\0"]:
        with pytest.raises(ValueError):
            notes.write(*node, "reader", name="data", text=bad)
    for params in (dict(offset=1), dict(offset=-1), dict(limit=0), dict(limit=64001)):
        with pytest.raises(ValueError):
            notes.read(*node, **params)
    monkeypatch.setattr(notes, "MAX_BYTES", 1024)
    with pytest.raises(ValueError, match="容量"):
        notes.write(*node, "reader", name="data", text="字" * 420)
    monkeypatch.setattr(notes, "MAX_NOTES", 1)
    notes.write(*node, "reader", name="data", text="small")
    with pytest.raises(ValueError, match="容量"):
        notes.write(*node, "reader", name="more", text="small")


def test_concurrent_same_title_no_overwrite(node):
    def publish(actor):
        try:
            return notes.write(*node, actor, name="list", text=actor)
        except ValueError as exc:
            assert "另存" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = [item for item in pool.map(publish, ["A", "B"]) if item]
    assert len(saved) == 1
    chosen = saved[0]
    assert notes.read(*node, note_id=chosen["note_id"])["text"] == chosen["author"]


def test_symlink_ancestors_and_linked_records_rejected(tmp_path, node):
    work, spec = node
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = work.path / "tmp"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        notes.write(*node, "reader", name="outside", text="bad")
    assert not list(target.iterdir())
    link.unlink()
    entry = notes.write(*node, "reader", name="internal", text="safe")
    path = link / spec["owner"] / (entry["note_id"] + ".json")
    original = path.rename(target / "source")
    path.symlink_to(original)
    with pytest.raises(ValueError):
        notes.read(*node, note_id=entry["note_id"])
    with pytest.raises(ValueError):
        notes.read(*node)
    path.unlink()
    path.hardlink_to(original)
    with pytest.raises(ValueError):
        notes.read(*node, note_id=entry["note_id"])


def test_save_failure_and_id_collision_leave_previous_note_intact(node, monkeypatch):
    original = notes.write(*node, "writer", name="first", text="unchanged")
    with monkeypatch.context() as mp:
        mp.setattr(notes.secrets, "token_hex", lambda n: original["note_id"][5:])
        with pytest.raises(ValueError, match="冲突"):
            notes.write(*node, "reader", name="second", text="new")
    with monkeypatch.context() as mp:

        def interrupted(*_):
            raise OSError("private path")

        mp.setattr(notes, "atomic_json", interrupted)
        with pytest.raises(ValueError, match="共享记录不可用") as exc:
            notes.write(*node, "writer", name="second", text="new")
        assert "private path" not in str(exc.value)
    assert notes.read(*node)["total"] == 1
    assert notes.read(*node, note_id=original["note_id"])["text"] == "unchanged"
