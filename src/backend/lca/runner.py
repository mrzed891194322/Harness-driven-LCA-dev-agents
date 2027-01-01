"""A persistent, serial workflow. Agent routing stays inside run_node."""

from __future__ import annotations

import threading
import uuid
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from . import annotations
from .contracts import initial_draft
from .journal import Journal, scrub
from .planning import Plan, digest, resolve, source_for
from .runtime import run_node
from .storage import Project, atomic_json, load_json, lock_file, safe_id
from .workspace import publish, stage


def _now():
    return datetime.now(UTC).isoformat()


def _spec(p: Project, task: dict, state: dict) -> tuple[dict, dict]:
    run = state["id"]
    (node,) = task["nodes"]
    out = node["output"]
    fields = task["plan"].get("fields", {})
    metadata = {
        "workflow": task["workflow"],
        "node": node["id"],
        "run": run,
        "definition": task["token"],
        "recipient": "project",
        "plan_fields": fields,
        "source_ids": [s["id"] for s in task["sources"]],
        "sources": [
            {k: s[k] for k in ("id", "name", "sha256")} for s in task["sources"]
        ],
    }
    if node.get("expert"):
        metadata["expert"] = node["expert"]
    if task.get("baseline") and out == "foreground":
        if not task.get("parent_draft"):
            raise ValueError("缺少修订底稿，请重新选择正式版本。")
        rows = task["parent_draft"]["data"]["items"]
        metadata["selection_sources"] = {
            row["id"]: {
                t["evidence_id"]: {"ref": t["ref"], "raw": deepcopy(t["raw"])}
                for t in row["trace"]
                if "evidence_id" in t
            }
            for row in rows
            if row.get("selection")
        }
        metadata["requested_selections"] = {
            r["item_id"]: r["evidence_id"]
            for r in task["plan"].get("revisions", [])
            if r.get("evidence_id")
        }
        metadata["inherited_selections"] = {
            row["id"]: row["selection"]["selected"]
            for row in rows
            if row.get("selection", {}).get("by") == "user"
            and row["selection"].get("selected")
        }
    if task["plan"].get("notes", "").strip() or any(
        s.get("notes", "").strip() for s in task.get("supplements", ())
    ):
        metadata["has_notes"] = True
    # The frozen plan, never the editable draft or database label, sets this limit.
    if fields.get("process_type"):
        metadata["process_type"] = fields["process_type"]
    spec = {
        **node,
        "node_id": node["id"],
        "workflow": task["workflow"],
        "project_id": p.path.name,
        "run_id": run,
        "key": out,
        "checkpoint": False,
        "owner": f"{run}--0",
        "schema": task["schemas"][out],
        "sources": task["sources"],
        **({"annotations": task["annotations"]} if task.get("annotations") else {}),
        **(
            {"revision_notes": task["revision_notes"]}
            if task.get("revision_notes")
            else {}
        ),
        "metadata": metadata,
        "workspace": True,
    }
    initial = task.get("restart_draft")
    if initial is None and task.get("parent_draft") is not None:
        initial = task["parent_draft"]
    if initial is None and task.get("baseline"):
        raise ValueError("缺少修订底稿，请重新选择正式版本。")
    if initial is None:
        initial = initial_draft(spec["schema"])
        if isinstance(initial.get("context"), dict):
            initial["context"].update(fields)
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
        # Never reinterpret a frozen conversion or binding as a fresh upload.
        if (
            prior["index"] != 0
            or len(task["nodes"]) != 1
            or task["nodes"][0].get("inputs")
            or task.get("inventory") is not None
            or task.get("inherited")
            or task.get("prepared_inventory")
        ):
            raise ValueError(
                "旧任务包含绑定或修订，不能续跑。可下载原版本后另行新建任务。"
            )
        frozen_plan = Plan.model_validate(task["plan"])
        if frozen_plan.mode == "revise" and task.get("baseline") != frozen_plan.base:
            raise ValueError("修订任务的父版记录不完整，不能续跑。")
        if frozen_plan.mode != "revise" and task.get("baseline") is not None:
            raise ValueError(
                "旧任务包含绑定或修订，不能续跑。可下载原版本后另行新建任务。"
            )
        task["plan"] = frozen_plan.model_dump(exclude={"token"})
        task["nodes"][0].pop("inputs", None)
        kept_baseline = task.get("baseline")
        kept_notes = task.get("revision_notes")
        for field in ("restart_draft", "inventory", "inherited"):
            task.pop(field, None)
        if kept_baseline:
            task["baseline"] = kept_baseline
        if kept_notes:
            task["revision_notes"] = kept_notes
        if prior.get("archived") and prior.get("key"):
            key = prior["key"]
            if self.p.owner(key) != f"{old}--0":
                raise ValueError("原工作稿已变化，不能续跑")
            task["restart_draft"] = self.p.read(key)["data"]
        known = {s["id"] for s in task["sources"]}
        extra = [
            source_for(self.p, sid)
            for sid in dict.fromkeys(source_ids)
            if sid not in known
        ]
        task["sources"].extend(extra)
        from .revision import generated

        if any(generated(s) for s in task["sources"]):
            raise ValueError("系统生成的说明文档不能作为输入资料")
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
        if frozen_plan.mode == "revise":
            from . import revision

            parent = revision.parent_manifest(self.p, task["output"], frozen_plan.base)
            rebuilt = revision.build(
                project_id=self.p.path.name,
                output=task["output"],
                base=frozen_plan.base,
                data=parent["data"],
                schema=task["schemas"][task["output"]],
                revisions=[item.model_dump() for item in frozen_plan.revisions],
                notes=frozen_plan.notes,
                source_ids=[s["id"] for s in task["sources"]],
            )
            task["revision_notes"] = rebuilt
            revision.apply_prompts(task["nodes"], rebuilt)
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
            if task.get("baseline"):
                state["mode"] = "revise"
                state["baseline"] = task["baseline"]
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
                    work.start(key, owner, initial, parent=task.get("baseline"))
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
                    if receipt["key"] != key or receipt["checkpoint"]:
                        raise ValueError("回执与本轮交付不一致")
                    event = {
                        "event": "delivery",
                        "node": spec["node_id"],
                        "agent": receipt["metadata"]["agent"],
                        "to": receipt["metadata"]["recipient"],
                        "key": key,
                        "version": receipt["version"],
                        "message": receipt["version"],
                        "digest": receipt["digest"],
                        "revision": receipt["revision"],
                    }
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
