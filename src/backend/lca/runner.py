"""A persistent, serial workflow. Agent routing stays inside run_node."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from . import annotations
from .definitions import mapping_eligible
from .journal import Journal, scrub
from .planning import Plan, digest, resolve, source_for
from .runtime import run_node
from .storage import Project, atomic_json, load_json, lock_file, safe_id
from .workspace import publish, stage


def _now():
    return datetime.now(UTC).isoformat()


def _output_type(schema: dict, output: str) -> str:
    field = schema.get("properties", {}).get("type")
    if isinstance(field, dict) and isinstance(field.get("const"), str):
        return field["const"]
    return f"{output}@1"


def _spec(p: Project, task: dict, state: dict) -> tuple[dict, dict | None]:
    i, run = state["index"], state["id"]
    node = task["nodes"][i]
    checkpoint = i < len(task["nodes"]) - 1
    out = node["output"]
    key = f"input-{run}" if checkpoint and task["nodes"][-1]["inputs"] else out
    plan = task["plan"]
    inputs = {}
    metadata = {
        "workflow": task["workflow"],
        "input_kind": plan["input_kind"],
        "node": node["id"],
        "run": run,
        "definition": task["token"],
        "conversion": checkpoint,
        "recipient": task["nodes"][i + 1]["id"] if checkpoint else "project",
        "source_ids": list(
            dict.fromkeys(task["inherited"] + [s["id"] for s in task["sources"]])
        ),
        "sources": [
            {k: s[k] for k in ("id", "name", "sha256")} for s in task["sources"]
        ],
    }
    # The frozen plan, never the editable draft or database label, sets this limit.
    process_type = plan.get("fields", {}).get("process_type")
    if out == "mapping" and process_type:
        metadata["process_type"] = process_type
    # Only explicit standard reuse binds an inventory in new plans. The
    # checkpoint path remains readable for runs frozen before this release.
    if node["inputs"]:
        inventory = (
            p.checkpoint(f"{run}--0")
            if i
            else load_json(p._file("inputs/inventory.json"))
        )
        inputs["inventory"] = inventory
        metadata.update(
            inventory_ids=[r["id"] for r in inventory["data"]["items"]],
            mapping_ids=mapping_eligible(inventory),
            inventory_digest=digest(inventory),
            inventory_version=f"cp-{run}--0"
            if i
            else task.get("prepared_inventory")
            or plan["inventory"]
            or task["sources"][0]["id"],
        )
    spec = {
        **node,
        "node_id": node["id"],
        "workflow": task["workflow"],
        "project_id": p.path.name,
        "run_id": run,
        "key": key,
        "checkpoint": checkpoint,
        "owner": f"{run}--{i}",
        "schema": task["schemas"][out],
        "sources": task["sources"],
        **({"annotations": task["annotations"]} if task.get("annotations") else {}),
        "inputs": inputs,
        "metadata": metadata,
        "workspace": True,
    }
    if i and not node["inputs"]:
        return spec, None  # keep the very same foreground.json from conversion
    initial = task.get("restart_draft") if not i else None
    if initial is None and not checkpoint:
        initial = task["baseline"]
    if initial is None:
        initial = {
            "id": out,
            "type": _output_type(spec["schema"], out),
            "context": dict(plan["fields"]),
            "coverage": "partial",
            "gaps": [],
            "data": {"items": []},
        }
        if initial["type"] in ("mapping@3", "mapping@4"):
            initial["context"].setdefault("database_status", "unknown")
            basis = inputs.get("inventory", {}).get("reference_flow")
            if basis and all(k in basis for k in ("name", "quantity", "unit")):
                initial["reference_flow"] = {
                    **{k: basis[k] for k in ("name", "quantity", "unit")},
                    "ref": "inventory#/reference_flow",
                }
    return spec, initial


class Runner:
    def __init__(self, root: Path, project_id: str, *, driver=None):
        self.root = root
        self.p = Project(root, project_id)
        self.driver = driver
        self.path = self.p.path / "runs"
        if self.path.resolve() != self.path:
            raise ValueError("运行目录无效")
        self.path.mkdir(exist_ok=True)
        self.latest = self.p._file("runs/current.json")

    def _run_path(self, run_id):
        folder = self.path / safe_id(run_id)
        if folder.resolve() != folder:
            raise ValueError("运行路径无效")
        return folder

    def _acquire(self):
        guard = self.p._file("runs/worker.lock").open("a+b")
        try:
            lock_file(guard, wait=False)
        except BlockingIOError as exc:
            guard.close()
            raise ValueError("项目已有任务运行中") from exc
        return guard

    def status(self):
        if not self.latest.exists():
            return None
        state = load_json(self.latest)
        if state["status"] == "running":
            try:
                guard = self._acquire()
            except ValueError:
                return state
            with guard:
                state = load_json(self.latest)
                if state["status"] == "running":
                    state.update(
                        status="needs_attention",
                        reason="进程中断。未回存的临时进度无法恢复，请重新开始。",
                    )
                    self._save(state)
        return state

    def _save(self, state):
        atomic_json(self._run_path(state["id"]) / "state.json", state)
        atomic_json(self.latest, state)

    def stop(self):
        state = self.status()
        if not state or state["status"] != "running":
            raise ValueError("没有运行中的任务")
        (self._run_path(state["id"]) / "stop").touch()
        return state

    def _restart(self, source_ids, notes):
        """A fresh execution from saved data, never a live session recovery."""
        prior = load_json(self.latest)
        if prior["status"] not in ("waiting_input", "paused", "needs_attention"):
            raise ValueError("当前运行不能重新开始")
        old = prior["id"]
        task = load_json(self._run_path(old) / "plan.json")
        task.pop("restart_draft", None)
        index = prior["index"]
        if prior.get("archived") and prior.get("key"):
            key = prior["key"]
            if self.p.owner(key) == f"{old}--{index}":
                task["restart_draft"] = self.p.read(key)["data"]
                if index and task["nodes"][index]["inputs"]:
                    task["inventory"] = self.p.checkpoint(f"{old}--0")
                    task["prepared_inventory"] = f"cp-{old}--0"
                task["nodes"] = task["nodes"][index:]
        known = {s["id"] for s in task["sources"]}
        extra = [
            source_for(self.p, sid)
            for sid in dict.fromkeys(source_ids)
            if sid not in known
        ]
        task["sources"].extend(extra)
        if any(annotations.is_generated(s) for s in task["sources"]):
            raise ValueError("用户注释文档由系统自动提供，不能作为输入资料或主清单")
        # Rebuild the annotation document from current user annotations for this run's files.
        refreshed = []
        for source in task["sources"]:
            current = source_for(self.p, source["id"])
            refreshed.append({**source, "note": current.get("note", "")})
        task["sources"] = refreshed
        annotation_doc = annotations.build(refreshed)
        if annotation_doc:
            task["annotations"] = annotation_doc
        else:
            task.pop("annotations", None)
        annotations.apply_prompts(task["nodes"], annotation_doc)
        if notes:
            for node in task["nodes"]:
                for role in node["agents"].values():
                    role["prompt"] += "\n研究者补充：" + notes
        task["restart_of"] = old
        task.setdefault("supplements", []).append(
            {
                "time": _now(),
                "source_ids": [s["id"] for s in extra],
                "notes": notes,
            }
        )
        return task

    def launch(
        self, plan: Plan | None = None, *, source_ids=(), notes="", background=True
    ):
        guard = self._acquire()
        try:
            if plan is not None:
                task = resolve(self.root, self.p, plan)
                if plan.token != task["token"]:
                    raise ValueError("计划、授权或资料已变化，请重新预览")
            else:
                task = self._restart(source_ids, notes)
            run_id = uuid.uuid4().hex
            folder = self._run_path(run_id)
            folder.mkdir(mode=0o700)
            state = {
                "id": run_id,
                "workflow": task["workflow"],
                "output": task["output"],
                "index": 0,
                "nodes": [n["id"] for n in task["nodes"]],
                "events": [],
                "created_at": _now(),
                "status": "running",
                "reason": "",
            }
            journal = Journal(folder, task["project_id"], task["workflow"])
            journal.append(
                "run_start",
                restart_of=task.get("restart_of"),
                plan=task["plan"],
                supplements=task.get("supplements", []),
                nodes=task["nodes"],
                definition=task["token"],
                sources=[
                    {"alias": f"S{i}", **{k: s[k] for k in ("id", "name", "sha256")}}
                    for i, s in enumerate(task["sources"], 1)
                ],
                schema_digests={k: digest(v) for k, v in task["schemas"].items()},
            )
            with self.p._locked():
                try:
                    work = stage(self.root, self.p, task, run_id)
                except Exception as exc:
                    journal.append("run_end", status="setup_error", reason=str(exc))
                    raise
                atomic_json(folder / "plan.json", task)
            journal.append(
                "workspace_ready", sources=[s["id"] for s in task["sources"]]
            )
            self._save(state)
            args = (guard, state, task, work, journal)
            if background:
                threading.Thread(target=self._work, args=args, daemon=True).start()
            else:
                self._work(*args)
            return load_json(folder / "state.json")
        except BaseException:
            guard.close()
            raise

    def _work(self, guard, state, task, work, journal):
        folder = self._run_path(state["id"])
        event_lock = threading.Lock()

        def stopped():
            return (folder / "stop").exists()

        def emit(event):
            with event_lock:
                event = dict(event)
                kind = event.pop("event", event.pop("type", "event"))
                archive_only = event.pop("_archive_only", False)
                event.setdefault("node", state["nodes"][state["index"]])
                # The short Pi tool notification is for the GUI only. The journal
                # already has a complete pair of call and result records.
                when = (
                    _now()
                    if event.pop("_preview_only", False)
                    else journal.append(kind, **event)
                )
                if not archive_only:
                    state["events"].append({**scrub(event), "type": kind, "time": when})
                    state["events"] = state["events"][-300:]
                    self._save(state)

        try:
            try:
                for index, node in enumerate(task["nodes"]):
                    state["index"] = index
                    if stopped():
                        state.update(status="paused", reason="用户请求暂停")
                        break
                    spec, initial = _spec(work, task, state)
                    owner, key = spec["owner"], spec["key"]
                    state["key"] = key
                    work.start(
                        key,
                        owner,
                        initial,
                        parent=None
                        if spec["checkpoint"]
                        else task["plan"]["base"] or None,
                    )
                    emit(
                        {"event": "node", "node": node["id"], "message": node["title"]}
                    )
                    result = run_node(
                        self.root, spec, emit, stopped, driver=self.driver
                    )
                    receipt = work.receipt(owner)
                    if not receipt:
                        status = result["status"]
                        state.update(
                            status=status
                            if status in ("waiting_input", "paused", "needs_attention")
                            else "needs_attention",
                            reason=result.get("reason") or "未收到交卷回执",
                        )
                        break
                    if (
                        receipt["key"] != key
                        or receipt["checkpoint"] != spec["checkpoint"]
                    ):
                        raise ValueError("回执与本轮交付不一致")
                    event = {
                        "event": "checkpoint" if spec["checkpoint"] else "delivery",
                        "node": spec["node_id"],
                        "agent": receipt["metadata"]["agent"],
                        "to": receipt["metadata"]["recipient"],
                        "key": key,
                        "version": receipt["version"],
                        "message": receipt["version"],
                        "digest": receipt["digest"],
                        "revision": receipt["revision"],
                    }
                    if spec["checkpoint"]:
                        emit(event)
            finally:
                publish(work, self.p, state["id"], len(task["nodes"]))
                state["archived"] = True
            if state["status"] == "running":
                # Only announce completion after the durable project copy exists.
                saved = self.p.receipt(owner)
                if not saved or saved["checkpoint"]:
                    raise ValueError("正式回执未归档")
                emit(event)
                journal.append(
                    "artifact",
                    node=spec["node_id"],
                    key=key,
                    version=saved["version"],
                    data=self.p.version(key, saved["version"]),
                )
                state.update(status="committed", version=saved["version"])
        except Exception as exc:
            state.update(
                status="needs_attention",
                reason=scrub(f"{type(exc).__name__}: {str(exc)[:500]}"),
            )
        finally:
            try:
                state["finished_at"] = _now()
                journal.append(
                    "run_end",
                    status=state["status"],
                    reason=state["reason"],
                    version=state.get("version"),
                    archived=state.get("archived", False),
                )
            finally:
                try:
                    self._save(state)
                finally:
                    guard.close()
