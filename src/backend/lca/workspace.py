"""The host alone imports and archives project data under the project worker lock."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from harness.tools.shared.control_openlca import system_receipts

from . import annotations, calculations, openlca_ledger, revision
from .planning import source_for
from .storage import Project, atomic_json, load_json, safe_id

# Restart reloads receipts saved with this draft. Revision copies the selected
# parent version and its archived receipts. Ordinary new runs do neither.
_RECEIPTS = (
    ("calculations", "calc_*.json", calculations),
    ("systems", "system_*.json", system_receipts),
)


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
    # A terminated worker may have persisted creation intents before publish().
    previous = work._file(".run.json")
    if previous.is_file():
        prior = safe_id(load_json(previous)["run_id"])
        build = f"records/{prior}--0/build.json"
        if work._file(build).is_file():
            openlca_ledger.sync(archive, prior, load_json(work._file(build)))
    if task.get("restart_of"):
        prior = safe_id(task["restart_of"])
        if archive._file(f"records/{prior}--0/build.json").exists():
            raise ValueError(
                "本轮已有写库记录，先核对归档的 build.json，不能自动重复写入。"
            )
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
        if "restart_draft" in task:
            old = safe_id(task["restart_of"])
            for kind, _, reader in _RECEIPTS:
                saved = archive._file(f"records/{old}--0/{kind}.json")
                if not saved.exists():
                    continue
                folder = work._file(f"runs/{safe_id(run_id)}/{kind}")
                for rid, receipt in load_json(saved).items():
                    atomic_json(folder / f"{safe_id(rid)}.json", receipt)
                    reader.read_record(folder, rid)
        if task.get("baseline"):
            parent = revision.copy_parent(work, archive, key, task["baseline"])
            if (
                task.get("parent_digest") is not None
                and task["parent_digest"] != parent["manifest"]["digest"]
            ):
                raise ValueError("父版本摘要不匹配，请重新选择修订版本。")
            if "restart_draft" not in task:
                folder = work._file(f"runs/{safe_id(run_id)}/calculations")
                for rid, receipt in revision.parent_receipts(
                    parent["manifest"]
                ).items():
                    atomic_json(folder / f"{safe_id(rid)}.json", receipt)
                    calculations.read_record(folder, rid)
    for name, schema in task["schemas"].items():
        atomic_json(work._file(f"schemas/{safe_id(name)}.json"), schema)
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
    if document := task.get("revision_notes"):
        dest = work._file(f"sources/{safe_id(document['id'])}/raw")
        dest.parent.mkdir(mode=0o700, parents=True)
        dest.write_bytes(document["content"].encode("utf-8"))
        dest.chmod(0o400)
        atomic_json(
            dest.with_name("info.json"),
            {k: v for k, v in document.items() if k not in ("content", "path")},
        )
        task["revision_notes"] = {
            **{k: v for k, v in document.items() if k != "content"},
            "path": str(dest),
        }
    return work


def publish(work: Project, archive: Project, run_id: str, count: int) -> None:
    """Publish only host-owned JSON for this execution. Never copy the workspace tree."""
    with work._locked(), archive._locked():
        run = load_json(work._file(".run.json"))
        if run["run_id"] != run_id:
            raise ValueError("工作区已切换")
        writes: dict = {}
        for kind, pattern, reader in _RECEIPTS:
            folder = work._file(f"runs/{safe_id(run_id)}/{kind}")
            records = {
                p.stem: reader.read_record(folder, p.stem)
                for p in sorted(folder.glob(pattern))
            }
            if records:
                writes[f"records/{run_id}--0/{kind}.json"] = records
        for index in range(count):
            owner = f"{safe_id(run_id)}--{index}"
            prefix = f"records/{owner}"
            start = work._file(f"{prefix}/start.json")
            if not start.exists():
                continue
            record = load_json(start)
            key = safe_id(record["key"])
            if record["owner"] != owner or key != run["output"]:
                raise ValueError("工作稿归属不匹配")
            writes[f"{prefix}/start.json"] = record
            build = f"{prefix}/build.json"
            if work._file(build).is_file():
                openlca_ledger.sync(archive, run_id, load_json(work._file(build)))
            reviews = work._file(f"{prefix}/reviews.json")
            if reviews.is_file():
                writes[f"{prefix}/reviews.json"] = load_json(reviews)
            for path in sorted(work._file(f"{prefix}/edits").glob("*.json")):
                if path.stem.isdecimal():
                    name = f"{prefix}/edits/{path.name}"
                    writes[name] = load_json(work._file(name))
            data, state = work._current(key)
            if state["owner"] != owner:
                raise ValueError("工作稿归属不匹配")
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
