"""Scripted AgentDriver for v5 tests: no model, no pi, writes files like an agent would."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from backend.workflow import layout
from backend.workflow.revisions import split
from backend.workflow.node_exits import TERMINALS
from backend.workflow.turn import TurnRequest, TurnResult

ISSUES = [{"where": "第一段", "problem": "第一段太短", "expected": "至少三句"}]
BLOCK = "上游资料缺少关键数据，本节点无法继续处理。"


def redo(target: str, artifact: str, field: str = "items[0].amount") -> dict:
    return {"status": "redo_upstream", "target_node": target, "artifact": artifact, "field": field,
            "evidence": "原始资料第 3 页写的是 5 kg，上游写成了 50 kg。", "requested_change": "把数量改为 5 kg"}


class FakeDriver:
    """``script`` maps (node, agent) -> actions consumed per turn (key may be "node@rev1").

    executor actions: "ok" (write produces, done), "blocked", a dict (submit as is, files written for done),
    a TurnResult, or any other string (written as the file body, then done).
    reviewer actions: "approve"/"ok", "reject", "terminate", "redo" (approve_redo_upstream), a dict or TurnResult.
    """

    def __init__(self, script: dict | None = None, on_turn: Callable[[TurnRequest], None] | None = None):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.calls: list[tuple[str, str, int, bool]] = []
        self.reqs: list[TurnRequest] = []
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self.on_turn = on_turn

    def _action(self, req: TurnRequest):
        for key in ((req.node.run_key, req.agent), (req.node.id, req.agent)):
            queue = self.script.get(key)
            if queue:
                return queue.pop(0)
        return "ok"

    def _submit_path(self, req: TurnRequest) -> Path:
        return layout.node_dir(req.workspace, req.node.run_key) / req.agent / f"attempt_{req.attempt}" / "submit.json"

    def _persist_submit(self, req: TurnRequest, submit: dict | None) -> Path | None:
        if submit is None:
            return None
        path = self._submit_path(req)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(submit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def _write(self, req: TurnRequest, body: str | None, before_hook: dict[Path, int] | None) -> None:
        for prod in req.node.produces:
            target = layout.produce_target(req.workspace, req.node, prod.path)
            _, _, ext = split(target.name)
            if ext:
                if body is None and before_hook is not None and target.is_file():
                    stat = target.stat()
                    if stat.st_size and before_hook.get(target) != stat.st_ctime_ns:
                        continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(body or f"{req.node.run_key} 的产出（第 {req.attempt} 轮）", encoding="utf-8")
            else:
                target.mkdir(parents=True, exist_ok=True)
                if any(p.is_file() for p in target.rglob("*")):
                    continue
                (target / "out.md").write_text(f"{req.node.run_key} 第 {req.attempt} 轮", encoding="utf-8")

    def _handoff_done(self, req: TurnRequest, *, summary: str) -> TurnResult:
        submit: dict = {"status": "done", "summary": summary}
        if req.node.produces and req.node.is_writer(req.agent):
            submit["artifacts"] = [p.path for p in req.node.produces]
        path = self._persist_submit(req, submit)
        return TurnResult(submit=submit, submit_path=path)

    def run_turn(self, req: TurnRequest) -> TurnResult:
        self.calls.append((req.node.run_key, req.agent, req.attempt, req.resume))
        self.reqs.append(req)
        self.prompts.append(req.prompt)
        self.systems.append(req.extra.get("system", ""))
        before_hook = None
        if self.on_turn:
            targets = [layout.produce_target(req.workspace, req.node, p.path) for p in req.node.produces]
            before_hook = {target: target.stat().st_ctime_ns for target in targets if target.is_file()}
            self.on_turn(req)
        action = self._action(req)
        if callable(action):
            return action(req)
        if isinstance(action, TurnResult):
            if action.submit and action.submit_path is None:
                action.submit_path = self._persist_submit(req, action.submit)
            return action
        done = {"status": "done", "summary": "done", "artifacts": [p.path for p in req.node.produces]}
        spec = req.node.spec_binding(req.workspace.parent, req.agent)
        if req.node.is_writer(req.agent) and not any(e.to in TERMINALS for e in req.node.outgoing(req.agent)):
            if action == "blocked":
                submit = {"status": "blocked", "reason": BLOCK}
                return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
            if isinstance(action, dict):
                path = self._persist_submit(req, action)
                if action.get("status") == "done" and req.node.is_writer(req.agent):
                    self._write(req, None, before_hook)
                return TurnResult(submit=action, submit_path=path)
            if action != "skip_write":
                body = None if action == "ok" else (action if isinstance(action, str) else None)
                self._write(req, body, before_hook)
            return self._handoff_done(req, summary=f"{req.node.run_key} 第 {req.attempt} 轮")
        if not (spec.on_enter or {}).get("review_target"):
            if action == "blocked":
                submit = {"status": "blocked", "reason": BLOCK}
                return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
            if isinstance(action, dict):
                if action.get("status") == "done" and req.agent != "orchestrator":
                    self._write(req, None, before_hook)
                return TurnResult(submit=action, submit_path=self._persist_submit(req, action))
            if req.agent == "orchestrator":
                orch_turns = sum(1 for c in self.calls if c[1] == "orchestrator")
                if orch_turns == 1:
                    submit = {"status": "assign_executor", "summary": "派工写作者"}
                    return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
                if orch_turns == 2:
                    submit = {"status": "assign_reviewer", "summary": "派工审核"}
                    return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
                return TurnResult(submit=done, submit_path=self._persist_submit(req, done))
            self._write(req, None if action == "ok" else action, before_hook)
            return TurnResult(submit=done, submit_path=self._persist_submit(req, done))
        if isinstance(action, dict):
            return TurnResult(submit=action, submit_path=self._persist_submit(req, action))
        if action in ("approve", "ok"):
            submit = {"verdict": "approve"}
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        if action == "reject":
            submit = {"verdict": "reject", "issues": ISSUES}
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        if action == "terminate":
            submit = {"verdict": "terminate", "reason": "交付物与计划完全不符，无法通过返工修正。"}
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        if action == "redo":
            submit = {"verdict": "approve_redo_upstream", "comment": "符合判据"}
            return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))
        submit = {"verdict": action}
        return TurnResult(submit=submit, submit_path=self._persist_submit(req, submit))