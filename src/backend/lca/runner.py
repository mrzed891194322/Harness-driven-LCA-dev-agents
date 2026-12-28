"""A persistent, serial workflow. Agent routing stays inside run_node."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from .planning import Plan, digest, resolve, source_for
from .runtime import run_node
from .storage import Project, atomic_json, load_json, lock_file, safe_id


def _now():
    return datetime.now(UTC).isoformat()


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
        "node": node["id"],
        "run": run,
        "definition": task["token"],
        "conversion": checkpoint,
        "source_ids": list(
            dict.fromkeys(task["inherited"] + [s["id"] for s in task["sources"]])
        ),
        "sources": [
            {k: s[k] for k in ("id", "name", "sha256")} for s in task["sources"]
        ],
    }
    if node["inputs"]:
        inventory = p.checkpoint(f"{run}--0") if i else task["inventory"]
        inputs["inventory"] = inventory
        metadata.update(
            inventory_ids=[r["id"] for r in inventory["data"]["items"]],
            inventory_digest=digest(inventory),
            inventory_version=f"cp-{run}--0"
            if i
            else plan["inventory"] or task["sources"][0]["id"],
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
        "inputs": inputs,
        "metadata": metadata,
        "resume": state.get("resume", False),
    }
    if i and not node["inputs"]:
        return spec, None  # keep the very same foreground.json from conversion
    initial = task["baseline"] if not checkpoint else None
    if initial is None:
        initial = {
            "id": out,
            "type": f"{out}@1",
            "context": dict(plan["fields"]),
            "coverage": "partial",
            "gaps": [],
            "data": {"items": []},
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
        self.latest = self.path / "current.json"

    def _run_path(self, run_id):
        folder = self.path / safe_id(run_id)
        if folder.resolve() != folder:
            raise ValueError("运行路径无效")
        return folder

    def _acquire(self):
        guard = (self.path / "worker.lock").open("a+b")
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
                        status="paused", reason="进程中断。可从最近一次接收记录恢复。"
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

    def launch(
        self, plan: Plan | None = None, *, source_ids=(), notes="", background=True
    ):
        guard = self._acquire()
        try:
            if plan is not None:
                task = resolve(self.root, self.p, plan)
                if plan.token != task["token"]:
                    raise ValueError("计划、授权或资料已变化，请重新预览")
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
                    "resume": False,
                }
                atomic_json(folder / "plan.json", task)
            else:
                state = load_json(self.latest)
                if state["status"] in ("committed", "cancelled"):
                    raise ValueError("已完成的运行不能续跑，请修订或重跑")
                folder = self._run_path(state["id"])
                task = load_json(folder / "plan.json")
                for s in task["sources"]:
                    if source_for(self.p, s["id"]) != s:
                        raise ValueError("原始资料已改变，无法按原计划恢复")
                bound = {s["id"] for s in task["sources"]}
                more = [
                    source_for(self.p, s)
                    for s in dict.fromkeys(source_ids)
                    if s not in bound
                ]
                if more or notes:
                    task["sources"].extend(more)
                    for n in task["nodes"][state["index"] :]:
                        for a in n["agents"].values():
                            if notes:
                                a["prompt"] += "\n研究者补充：" + notes
                    task.setdefault("supplements", []).append(
                        {
                            "time": _now(),
                            "source_ids": [s["id"] for s in more],
                            "notes": notes,
                        }
                    )
                    atomic_json(folder / "plan.json", task)
                state["resume"] = True
            (folder / "stop").unlink(missing_ok=True)
            state.update(status="running", reason="")
            self._save(state)
            if background:
                worker = threading.Thread(
                    target=self._work, args=(guard, state, task), daemon=True
                )
                worker.start()
            else:
                self._work(guard, state, task)
            return load_json(self.latest)
        except BaseException:
            guard.close()
            raise

    def _work(self, guard, state, task):
        folder = self._run_path(state["id"])
        event_lock = threading.Lock()

        def stopped():
            return (folder / "stop").exists()

        def emit(event):
            with event_lock:
                event = dict(event)
                event["time"] = _now()
                event["type"] = event.pop("event", event.get("type", "event"))
                state["events"].append(event)
                state["events"] = state["events"][-300:]
                self._save(state)

        try:
            while state["index"] < len(task["nodes"]):
                spec, initial = _spec(self.p, task, state)
                owner, key = spec["owner"], spec["key"]
                state["key"] = key
                if stopped():
                    state.update(status="paused", reason="用户请求暂停")
                    break
                receipt = self.p.receipt(owner)
                if not receipt:
                    self.p.start(
                        key,
                        owner,
                        initial,
                        parent=None
                        if spec["checkpoint"]
                        else task["plan"]["base"] or None,
                    )
                    emit(
                        {
                            "event": "node",
                            "node": spec["node_id"],
                            "message": spec["title"],
                        }
                    )
                    result = run_node(
                        self.root, spec, emit, stopped, driver=self.driver
                    )
                    receipt = self.p.receipt(owner)
                    if not receipt:
                        status = result["status"]
                        state.update(
                            status=status
                            if status in ("waiting_input", "paused", "needs_attention")
                            else "needs_attention",
                            reason=result.get("reason") or "未收到交卷回执",
                        )
                        break
                if receipt["key"] != key or receipt["checkpoint"] != spec["checkpoint"]:
                    raise ValueError("回执与本轮交付不一致")
                emit(
                    {
                        "event": "checkpoint" if spec["checkpoint"] else "delivery",
                        "node": spec["node_id"],
                        "message": receipt["version"],
                    }
                )
                if not spec["checkpoint"]:
                    state.update(
                        status="committed", version=receipt["version"], reason=""
                    )
                    break
                state.update(index=state["index"] + 1, resume=False)
                self._save(state)
        except Exception as exc:
            state.update(
                status="needs_attention",
                reason=f"{type(exc).__name__}: {str(exc)[:500]}",
            )
        finally:
            try:
                self._save(state)
            finally:
                guard.close()
