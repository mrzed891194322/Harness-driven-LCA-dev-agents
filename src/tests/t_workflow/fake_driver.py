"""Scripted AgentDriver for harness-arch-v6 tests: no model, no pi.

Each turn builds the real launch spec (``PiDriver.launch_spec``), then calls the real ``harness_control``
``send`` / ``deliver`` in-process with that binding env, so accepted envelopes, PathGuard and message checks
are the production ones. ``script`` maps ``(node_id or run_key, agent)`` to a list of per-turn actions.

Actions
- orchestrator: ``"auto"`` (dispatch writer → send reviewer → deliver submit), ``"submit"``, ``"blocked"``,
  ``"failed"``, ``("redo", target)``, ``("send", to, intent)``, a dict (``exit`` → deliver, else send).
- worker: ``"auto"`` (write own slots, report), ``"skip_write"``, ``"blocked"``, ``("write", body)``, a dict.
- reviewer: ``"auto"`` / ``"approve"`` (allow_submit), ``"rework"``, ``"blocked"``, a dict.
- any role: a ``TurnResult`` (returned as is) or a callable ``(req, call) -> TurnResult``.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend.core.runtime.model_profiles import ModelProfile
from backend.workflow import layout, messages
from backend.workflow.pi_driver import PiDriver
from backend.workflow.submit_archive import archive_submit
from backend.workflow.turn import TurnRequest, TurnResult

ISSUES = [{"where": "第一段", "problem": "第一段太短", "expected": "至少三句"}]
BLOCK = "上游资料缺少关键数据，本节点无法继续处理，已检查计划与输入目录。"


def redo(target: str, artifact: str = "note/note.md", field: str = "items[0].amount") -> dict:
    return {"exit": "redo_upstream", "target_node": target, "artifact": artifact, "field": field,
            "evidence": "原始资料第 3 页写的是 5 kg，上游写成了 50 kg。", "requested_change": "把数量改为 5 kg"}


@contextmanager
def _env(values: dict[str, str]):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class Call:
    """Calls one ``harness_control`` tool with the turn's real binding env."""

    def __init__(self, root: Path, req: TurnRequest):
        self.req = req
        driver = PiDriver(root, ModelProfile("offline", "test", "m"), runtime=object())
        self.spec, _ = driver.launch_spec(req)
        self.env = dict(self.spec.mcp_bindings[layout.CONTROL_SERVER]["env"])
        self.submit_file = Path(self.env["WORKFLOW_SUBMIT_FILE"])
        self.replies: list[dict] = []

    def __call__(self, tool: str, args: dict) -> dict:
        from harness.tools.harness_control import main

        with _env(self.env):
            reply = getattr(main, tool)(dict(args))
        self.replies.append(reply)
        return reply

    def result(self) -> TurnResult:
        """What PiDriver returns after the session settles: the archived accepted envelope, if any."""
        if not self.submit_file.is_file():
            return TurnResult(error="no accepted send/deliver", abort_reason="too_many_rejections", aborted=True)
        submit = json.loads(self.submit_file.read_text(encoding="utf-8"))
        path = archive_submit(self.submit_file.parent, self.req.attempt, submit, live=self.submit_file)
        return TurnResult(submit=submit, submit_path=path)


class FakeDriver:
    def __init__(self, root: Path, script: dict | None = None, *,
                 on_turn: Callable[[TurnRequest], None] | None = None,
                 content: Callable[[TurnRequest, str, Path], None] | None = None):
        self.root = root
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.on_turn = on_turn
        self.content = content
        self.calls: list[tuple[str, str, int]] = []
        self.reqs: list[TurnRequest] = []
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self.replies: list[tuple[str, str, list[dict]]] = []
        self.specs: list[Any] = []

    # ---------- helpers ----------
    def _action(self, req: TurnRequest):
        for key in ((req.node.run_key, req.agent), (req.node.id, req.agent)):
            queue = self.script.get(key)
            if queue:
                return queue.pop(0)
        return "auto"

    @staticmethod
    def _rel(req: TurnRequest, slot: str) -> str:
        return f"artifacts/{req.node.slot_path(slot)}"

    def _files(self, req: TurnRequest, slots, mode: str) -> list[dict]:
        return [{"path": self._rel(req, s), "mode": mode} for s in slots]

    def _write(self, req: TurnRequest, body: str | None = None) -> None:
        for slot in req.node.agent(req.agent).writes:
            target = req.workspace / self._rel(req, slot)
            if self.content:
                self.content(req, slot, target)
                continue
            if "." in target.name:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(body or f"{req.node.run_key} {slot} 第 {req.attempt} 轮\n", encoding="utf-8")
            else:
                target.mkdir(parents=True, exist_ok=True)
                (target / "out.json").write_text(json.dumps({"round": req.attempt}), encoding="utf-8")

    def _last_inbound(self, req: TurnRequest) -> dict | None:
        recs = [r for r in messages.load_all(req.workspace, req.node.run_path) if r.get("to") == req.agent]
        return recs[-1] if recs else None

    def _msg(self, req, to, intent, body, **extra) -> dict:
        return {"to": to, "intent": intent, "for_spec": req.node.produces.spec, "body": body, **extra}

    # ---------- default policies ----------
    def _orchestrator(self, req: TurnRequest, action) -> tuple[str, dict]:
        node = req.node
        writer = next((a for a in node.agents if node.is_writer(a)), node.agents[0])
        reviewer = next(iter(node.agents_of("reviewer")), None)
        all_slots = list(node.produces.slots)
        if isinstance(action, dict):
            return ("deliver" if "exit" in action else "send"), action
        if isinstance(action, tuple) and action[0] == "redo":
            return "deliver", redo(action[1])
        if isinstance(action, tuple) and action[0] == "send":
            return "send", self._msg(req, action[1], action[2], "按要求处理。")
        if action == "submit":
            return "deliver", {"exit": "submit", "summary": "交付物齐全，已审核。"}
        if action == "blocked":
            return "deliver", {"exit": "blocked", "reason": BLOCK}
        if action == "failed":
            return "deliver", {"exit": "failed", "reason": "交付物与计划完全不符，无法通过返工修正。"}
        last = self._last_inbound(req)
        if last is None or "<check_failure>" in req.prompt and last.get("from") == reviewer:
            return "send", self._msg(req, writer, "dispatch", "按交付说明完成全部槽位。",
                                     files=self._files(req, node.agent(writer).writes, "rw"))
        verdict = last.get("verdict") or {}
        if last.get("intent") == "review" and verdict.get("decision") == "rework":
            target = verdict.get("target") or writer
            return "send", self._msg(req, target, "dispatch", "按审核意见返工：" + json.dumps(verdict.get("issues"),
                                     ensure_ascii=False), files=self._files(req, node.agent(target).writes, "rw"))
        if last.get("intent") == "review" or reviewer is None:
            return "deliver", {"exit": "submit", "summary": "交付物齐全，已审核。"}
        if last.get("intent") == "blocked":
            return "deliver", {"exit": "blocked", "reason": last.get("reason") or BLOCK}
        return "send", self._msg(req, reviewer, "dispatch", "请审核交付物。", files=self._files(req, all_slots, "ro"))

    def _worker(self, req: TurnRequest, action) -> tuple[str, dict]:
        orch = req.node.orchestrator
        if isinstance(action, dict):
            return "send", action
        if action == "blocked":
            return "send", self._msg(req, orch, "blocked", "无法继续", reason=BLOCK)
        if action != "skip_write":
            self._write(req, action[1] if isinstance(action, tuple) and action[0] == "write" else None)
        writes = req.node.agent(req.agent).writes
        return "send", self._msg(req, orch, "report", f"完成第 {req.attempt} 轮。",
                                 files=self._files(req, writes, "ro"))

    def _reviewer(self, req: TurnRequest, action) -> tuple[str, dict]:
        orch = req.node.orchestrator
        if isinstance(action, dict):
            return "send", action
        if action == "blocked":
            return "send", self._msg(req, orch, "blocked", "无法审核", reason=BLOCK)
        if action == "rework":
            writer = next((a for a in req.node.agents if req.node.is_writer(a)), req.node.agents[0])
            return "send", self._msg(req, orch, "review", "有问题",
                                     verdict={"decision": "rework", "target": writer, "issues": ISSUES})
        return "send", self._msg(req, orch, "review", "符合判据", verdict={"decision": "allow_submit"})

    def run_turn(self, req: TurnRequest) -> TurnResult:
        self.calls.append((req.node.run_key, req.agent, req.attempt))
        self.reqs.append(req)
        self.prompts.append(req.prompt)
        self.systems.append(req.extra.get("system", ""))
        if self.on_turn:
            self.on_turn(req)
        action = self._action(req)
        if isinstance(action, TurnResult):
            return action
        call = Call(self.root, req)
        self.specs.append(call.spec)
        if callable(action):
            return action(req, call)
        kind = req.node.kind(req.agent)
        policy = {"orchestrator": self._orchestrator, "worker": self._worker, "reviewer": self._reviewer}[kind]
        tool, args = policy(req, action)
        call(tool, args)
        self.replies.append((req.node.run_key, req.agent, call.replies))
        return call.result()
