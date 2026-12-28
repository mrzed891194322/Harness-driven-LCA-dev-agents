"""The host alone imports and archives project data under the project worker lock."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import annotations, calculations
from .planning import source_for
from .storage import Project, atomic_json, load_json, safe_id


def _clear(path: Path) -> None:
    # Never follow another project's tree, or remove the shared workspace root.
    if path.resolve() != path or path.is_symlink() or path.is_mount():
        raise ValueError("工作区路径无效")

    def retry(fn, name, exc):
        # Previously staged sources can be read-only on Windows.
        if (
            os.name != "nt"
            or not isinstance(exc, PermissionError)
            or os.path.islink(name)
        ):
            raise exc
        os.chmod(name, 0o600)
        fn(name)

    shutil.rmtree(path, onexc=retry)
    path.mkdir(mode=0o700)


def stage(root: Path, archive: Project, task: dict, run_id: str) -> Project:
    """Start empty, import only selected inputs and give Pi only staged paths."""
    work = Project(root, archive.path.name, workspace=True)
    _clear(work.path)
    key = safe_id(task["output"])
    with archive._locked():
        versions = archive._versions(key)
        state = archive._file(f"states/{key}.json")
        atomic_json(
            work._file(".run.json"),
            {
                "run_id": run_id,
                "output": key,
                "version": f"v{int(versions[0][1:]) + 1 if versions else 1}",
                "revision": load_json(state)["revision"] if state.exists() else 0,
            },
        )
        records = {}
        if parent := task["plan"]["base"]:
            # Only the chosen comparison base is needed to compute a revision diff.
            data = archive.version(key, parent)
            prefix = f"history/{key}/{safe_id(parent)}"
            atomic_json(work._file(f"{prefix}/{key}.json"), data)
            manifest = load_json(archive._file(f"{prefix}/manifest.json"))
            atomic_json(work._file(f"{prefix}/manifest.json"), manifest)
            records.update(manifest.get("calculations", {}))
        if task.get("restart_draft"):
            old = safe_id(task["restart_of"])
            saved = archive._file(f"records/{old}--0/calculations.json")
            if saved.exists():
                records.update(load_json(saved))
        for rid, receipt in records.items():
            target = calculations.directory(work, run_id) / f"{safe_id(rid)}.json"
            atomic_json(target, receipt)
    for name, schema in task["schemas"].items():
        atomic_json(work._file(f"schemas/{safe_id(name)}.json"), schema)
    if task["inventory"] is not None:
        atomic_json(work._file("inputs/inventory.json"), task["inventory"])
    staged = []
    for item in task["sources"]:
        src = source_for(archive, item["id"])
        if src["sha256"] != item["sha256"]:
            raise ValueError("资料在绑定后发生变化")
        dest = work._file(f"sources/{safe_id(src['id'])}/raw")
        dest.parent.mkdir(mode=0o700, parents=True)
        shutil.copyfile(src["path"], dest)
        dest.chmod(0o400)
        atomic_json(
            dest.with_name("info.json"), {k: v for k, v in src.items() if k != "path"}
        )
        staged.append(source_for(work, src["id"]))
    task["sources"] = staged
    if document := task.get("annotations"):
        with archive._locked():
            annotations.refresh_project(archive)
            stored = annotations.persist(archive, document)
            dest = work._file(f"sources/{safe_id(stored['id'])}/raw")
            dest.parent.mkdir(mode=0o700, parents=True)
            shutil.copyfile(stored["path"], dest)
            dest.chmod(0o400)
            atomic_json(
                dest.with_name("info.json"),
                {k: v for k, v in stored.items() if k != "path"},
            )
            task["annotations"] = source_for(work, stored["id"])
    return work


def publish(work: Project, archive: Project, run_id: str, count: int) -> None:
    """Publish only host-owned JSON for this execution. Never copy the workspace tree."""
    with work._locked(), archive._locked():
        run = load_json(work._file(".run.json"))
        if run["run_id"] != run_id:
            raise ValueError("工作区已切换")
        writes: dict = {}
        folder = calculations.directory(work, run_id)
        records = {
            p.stem: calculations.read_record(folder, p.stem)
            for p in sorted(folder.glob("calc_*.json"))
        }
        if records:
            writes[f"records/{run_id}--0/calculations.json"] = records
        for index in range(count):
            owner = f"{safe_id(run_id)}--{index}"
            prefix = f"records/{owner}"
            start = work._file(f"{prefix}/start.json")
            if not start.exists():
                continue
            record = load_json(start)
            key = safe_id(record["key"])
            if record["owner"] != owner or key not in {
                run["output"],
                f"input-{run_id}",
            }:
                raise ValueError("工作稿归属不匹配")
            writes[f"{prefix}/start.json"] = record
            reviews = work._file(f"{prefix}/reviews.json")
            if reviews.is_file():
                writes[f"{prefix}/reviews.json"] = load_json(reviews)
            for path in sorted(work._file(f"{prefix}/edits").glob("*.json")):
                if path.stem.isdecimal():
                    name = f"{prefix}/edits/{path.name}"
                    writes[name] = load_json(work._file(name))
            data, state = work._current(key)
            # The target may have taken over the converter's draft in place.
            if state["owner"] == owner:
                writes[work._draft(key)] = data
                writes[f"states/{key}.json"] = state
            receipt = work.receipt(owner)
            if not receipt:
                writes[f"{prefix}/checkpoint.json"] = data
                continue
            if receipt["owner"] != owner or receipt["key"] != key:
                raise ValueError("回执归属不匹配")
            if receipt["checkpoint"]:
                writes[f"{prefix}/checkpoint.json"] = work.checkpoint(owner)
            else:
                version = receipt["version"]
                base = f"history/{key}/{safe_id(version)}"
                if version != run["version"] or archive._file(base).exists():
                    raise ValueError("正式版本冲突，未覆盖原有成果")
                value = work.version(key, version)
                if receipt["digest"] != state["digest"] or value != data:
                    raise ValueError("正式成果与回执不符")
                writes[f"{base}/{key}.json"] = value
                writes[f"{base}/manifest.json"] = receipt
            writes[f"{prefix}/receipt.json"] = receipt
        if writes:
            archive._commit(writes)
