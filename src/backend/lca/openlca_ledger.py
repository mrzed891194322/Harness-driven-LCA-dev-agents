"""Host-only index of creation events. Never infer ownership from links or a category."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from harness.tools.shared.control_openlca.category import locked_category

from .storage import Project, _digest, load_json, safe_id

_INDEX = "openLCA.json"
_KINDS = {"Process", "Flow", "ProductSystem"}


def _record(run_id: str) -> str:
    return f"records/{safe_id(run_id)}--0/build.json"


def _entry(project_id: str, run_id: str, log: dict) -> dict:
    # Old logs lack project/category and individual read-back events. Keep their
    # receipts visible, but never promote them to verified objects.
    if (
        log.get("project_id", project_id) != project_id
        or log.get("owner") != f"{run_id}--0"
    ):
        raise ValueError("openLCA 写库记录的项目或运行编号不匹配。")
    objects, pending = [], []
    category = log.get("category")
    for event in log["events"]:
        kind, phase = event.get("kind"), event.get("phase")
        if kind not in _KINDS:
            continue
        item = {key: event.get(key) for key in ("kind", "id", "name", "category")}
        if phase == "intent":
            pending.append(item)
        elif phase == "created" and item["id"] and pending:
            # Older IPC assigned the product system's ID after submission.
            if pending[-1] != item and not (
                kind == "ProductSystem" and pending[-1] == dict(item, id=None)
            ):
                continue
            pending.pop()
            objects.append(dict(**item, readback_verified=False))
        elif phase == "first_read" and kind == "ProductSystem" and objects:
            # Absent = no observation. Null = the native system was at root.
            if all(objects[-1][k] == v for k, v in item.items()):
                objects[-1].setdefault("first_category", event["observed_category"])
        elif phase == "verified" and objects:
            if (
                log.get("project_id") == project_id
                and category
                and category == event.get("category")
                and all(objects[-1][k] == v for k, v in item.items())
            ):
                objects[-1]["readback_verified"] = True
    return dict(
        status=log["status"],
        parent=log.get("parent"),
        category=category,
        database_label=log.get("database"),
        endpoint=log.get("endpoint"),
        build_digest=_digest(log),
        objects=objects,
        pending_intents=pending,
    )


def _recorded_runs(archive: Project) -> set[str]:
    return {
        path.parent.name.removesuffix("--0")
        for path in archive._file("records").glob("*--0/build.json")
    }


def _index(archive: Project) -> dict:
    if archive.workspace:
        raise ValueError("请从项目长期档案核查 openLCA 记录。")
    path = archive._file(_INDEX)
    pid = archive.path.name
    if path.exists():
        index = load_json(path)
        if (
            not isinstance(index, dict)
            or index.get("format") != 1
            or index.get("project_id") != pid
            or not isinstance(index.get("runs"), dict)
        ):
            raise ValueError("openLCA 清单损坏或不属于本项目。")
        return index
    # First use on an older project: index only this project's host build logs.
    runs = {}
    for run_id in sorted(_recorded_runs(archive)):
        raw = load_json(archive._file(_record(run_id)))
        runs[run_id] = _entry(pid, run_id, raw)
    return dict(format=1, project_id=pid, runs=runs)


def _extends(previous: dict, log: dict) -> bool:
    if previous["status"] == "verified":
        # An edit failure may downgrade a verified build, retaining the evidence.
        if log["status"] != "check_required" or log["events"] != previous["events"]:
            return False
    elif previous["status"] != "writing":
        return False
    return log["events"][: len(previous["events"])] == previous["events"] and all(
        log.get(k) == v for k, v in previous.items() if k not in {"status", "events"}
    )


def sync(archive: Project, run_id: str, log: dict) -> None:
    """Atomically mirror one growing event log and its index, even before publish."""
    name = _record(run_id)
    with archive._locked():
        index = _index(archive)
        runs = index["runs"]
        path = archive._file(name)
        if path.exists():
            previous = load_json(path)
            if runs.get(run_id) != _entry(archive.path.name, run_id, previous):
                raise ValueError("openLCA 清单与原始记录不一致，请先核查。")
            if previous == log:
                if not archive._file(_INDEX).exists():
                    archive._commit({_INDEX: index})
                return
            if not _extends(previous, log):
                raise ValueError("不能覆盖原有 openLCA 写库记录。")
        elif runs.keys() != _recorded_runs(archive):
            raise ValueError("openLCA 清单或原始记录缺失，请先核查。")
        runs[run_id] = _entry(archive.path.name, run_id, log)
        archive._commit({name: log, _INDEX: index})


def preview(archive: Project) -> dict:
    """Check archived evidence only. IPC does not attest database identity or inbound use."""
    blockers = [
        "database_identity_unknown",
        "live_objects_unchecked",
        "inbound_references_unknown",
    ]
    with archive._locked():
        index = _index(archive)
        if index["runs"].keys() != _recorded_runs(archive):
            raise ValueError("openLCA 清单或原始记录缺失，请先核查。")
        try:
            category = locked_category()
        except ValueError:
            category = None
            blockers.append("category_unconfigured")
        for run_id, entry in index["runs"].items():
            path = archive._file(_record(run_id))
            if (
                not path.is_file()
                or _entry(archive.path.name, run_id, load_json(path)) != entry
            ):
                raise ValueError("openLCA 清单与原始记录不一致，请先核查。")
            if (
                entry["status"] != "verified"
                or entry["pending_intents"]
                or not entry["objects"]
                or not all(obj["readback_verified"] for obj in entry["objects"])
            ):
                blockers.append(f"{run_id}:check_required")
            if not entry["category"] or entry["category"] != category:
                blockers.append(f"{run_id}:category_mismatch")
            if any(
                "first_category" in obj and obj["first_category"] != entry["category"]
                for obj in entry["objects"]
            ):
                blockers.append(f"{run_id}:first_category_mismatch")
    return dict(**index, allowed=False, blockers=blockers)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="离线核查项目 openLCA 清单，不连接或清理数据库。"
    )
    parser.add_argument("project_id")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    try:
        pid = safe_id(args.project_id)
        if not (root / ".local" / "projects" / pid).is_dir():
            parser.error("项目档案不存在。")
        print(json.dumps(preview(Project(root, pid)), ensure_ascii=False, indent=2))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
