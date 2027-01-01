"""Agent-chosen contacts, with one bounded return for an exhausted helper."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from time import monotonic
from typing import TypedDict

from langgraph.graph import END, StateGraph

from . import annotations, revision
from .control import Control, descriptors, source_catalog
from .pi import BudgetStop, run_pi
from .storage import Project, atomic_json, load_json, safe_id


class State(TypedDict):
    actor: str
    message: str
    turns: int
    sender: str
    recovered: bool
    delivery_revision: int | None
    result: dict


def _prompt(spec: dict, message: str, actor: str) -> str:
    role = spec["agents"][actor]
    grants = role.get("controls")
    tools = role.get("tools", [])
    sources = grants is None or "read_source" in grants
    pdf = any(t.startswith("file_reader.") for t in tools)
    catalog = [
        {
            k: s[k]
            for k in (
                ("alias", "id", "name", "note") if sources else ("alias", "id", "name")
            )
        }
        for s in source_catalog(spec)
        if sources or (pdf and s["id"] != (spec.get("annotations") or {}).get("id"))
    ]
    if role.get("grouped"):
        lines = []
        if "read" in (grants or ()):
            lines.append("先用 schema.read {} 读主稿。")
        if sources and catalog:
            lines.append(
                '原件用 reader.read {"source":"S1"}，长结果按 next_offset 续读。引用用完整 ID#位置。'
            )
        lines.extend(
            [
                json.dumps(
                    {"主稿": spec["key"], "授权资料": catalog}, ensure_ascii=False
                ),
                message,
            ]
        )
        return "\n".join(lines)
    model = "build_model" in (grants or ())
    context = {"主稿": spec["key"], "授权资料": catalog}
    prompt = []
    if not model and (grants is None or "read" in grants):
        prompt.append(
            "用 read() 核对主稿，只有主稿接受 revision。可用 index=true 查行号、item_ids 取条目。"
        )
    if not model and (grants is None or "inspect_schema" in grants):
        prompt.append(
            "用 inspect_schema(field=字段名) 定位，inspect_schema(path=对象指针) 查看结构。"
        )
    can_edit = "edit" in grants if grants is not None else role.get("write")
    if can_edit and not model:
        prompt.append(
            "用 edit(path=对象指针,fields=字段值对象) 只改指定项，资料原件只读。"
        )
    if sources and spec.get("annotations"):
        prompt.append(annotations.instruction(spec["annotations"]))
    if sources and spec.get("revision_notes"):
        prompt.append(revision.instruction(spec["revision_notes"]))
    if catalog:
        prompt.append(
            "资料短编号如 S1，证据 ref 使用完整 id#定位。长结果按 next_offset 续读。"
        )
        if sources and not model:
            prompt.append(
                "文本和办公文档用 read(source=短编号)，读取失败不能当作原文没有数据。"
            )
        pdf_help = not model or any(
            str(s.get("name", "")).lower().endswith(".pdf") for s in catalog
        )
        if pdf_help and "file_reader.pdf_read" in tools:
            prompt.append(
                "PDF 用 file_reader.pdf_read(source=短编号,page=页码)，layout=true 核对表格。文字层可能缺少图内数据。"
            )
        if pdf_help and "file_reader.pdf_search" in tools:
            prompt.append("pdf_search(source,query) 定位关键词。")
        if pdf_help and "file_reader.pdf_render" in tools:
            prompt.append(
                "图表先用 pdf_render(source,page) 确认子图和工况，小字用 region=[左,上,右,下] 局部放大，"
                "坐标按可见整页左上角起算，范围 0 到 1。保留 region_ref。模型不能读图时注明页码与缺口，必要时请求人工补充。"
            )
    prompt.extend((json.dumps(context, ensure_ascii=False), message))
    if model:
        prompt.append(
            '第一步 read {}，核对主稿 revision。计划已填。文本和办公文档另调 read {"source":"S1"}，按实际资料编号读取。'
            if sources and catalog
            else "核对主稿请调 read {}。"
        )
    return "\n".join(prompt)


def _return_to(spec: dict, state: State) -> str | None:
    """Stay on a declared edge, with no recovery loop or submit on another's behalf."""
    actor, author = state["actor"], spec["delivery"]["by"]
    if actor == author or state["recovered"]:
        return None
    contacts = spec["agents"][actor].get("contacts", [])
    for target in (author, state["sender"]):
        if target != actor and target in contacts and target in spec["agents"]:
            return target
    return None


def _return_note(spec: dict, actor: str, target: str, stop: BudgetStop) -> str:
    permitted = (
        descriptors(spec, target)
        .get("read", {})
        .get("inputSchema", {})
        .get("properties", {})
    )
    refs = [
        rid
        for rid in stop.receipts
        if (rid.startswith("provider_") and "provider_receipt_id" in permitted)
        or (rid.startswith("calc_") and "calculation_id" in permitted)
    ]
    message = (
        f"宿主提示：{actor} 达到当前角色限制（{stop.reason}），未主动交接。"
        "工作稿已保留，请重新读取并独立核对。请自行决定继续、联系其他角色或结束本回合。"
    )
    if refs:
        message += "可用 read 核实的近期回执编号（尚未判断适用性）：" + "、".join(refs)
    if "control_openlca.read_system_result" in spec["agents"][target].get("tools", []):
        systems = [rid for rid in stop.receipts if rid.startswith("system_")]
        if systems:
            message += (
                "本轮系统回执："
                + "、".join(systems)
                + "。求解结果可用 control_openlca.read_system_result(system_receipt_id=编号, section='inventory') 分页核对。"
            )
    return message


def run_node(root: Path, spec: dict, emit, stopped, *, driver=None) -> dict:
    """Run until a receipt, a pause or a bounded stop. Driver is for offline tests."""
    root = root.resolve()
    project = Project(root, spec["project_id"], workspace=spec.get("workspace", False))
    owner = safe_id(spec["owner"])
    safe_id(spec["run_id"])
    safe_id(spec["node_id"])
    out = project.path / "runs" / spec["run_id"] / "nodes" / owner
    if out.resolve() != out:
        raise ValueError("运行目录不合法。")
    cursor = out / "cursor.json"
    budget = int(spec.get("budget", 20))
    agents = spec["agents"]

    def accepted():
        receipt = project.receipt(owner)
        if receipt and (
            receipt["key"] != spec["key"] or receipt["checkpoint"] != spec["checkpoint"]
        ):
            raise ValueError("节点交付记录与主文件不一致。")
        return {"status": "accepted", "receipt": receipt} if receipt else None

    if record := accepted():
        return record
    if budget <= 0:
        raise ValueError("回合预算必须为正数。")
    if project.owner(spec["key"]) != owner:
        raise ValueError("工作稿已转交。")
    start = {"actor": spec["entry"], "message": "请按岗位要求开始工作。", "sequence": 0}
    if spec.get("resume") and cursor.exists():
        start = load_json(cursor)
        start["message"] = "从上次进度继续。请重新读取工作稿。\n" + start["message"]
    if start["actor"] not in agents:
        raise ValueError("起始角色未在节点中声明。")
    names = {safe_id(actor): f"role_{i}" for i, actor in enumerate(agents)}

    def turn(state: State) -> dict:
        actor = state["actor"]
        if stopped():
            return {"result": {"status": "paused", "reason": "用户暂停。"}}
        if state["turns"] >= budget:
            return {
                "result": {
                    "status": "needs_attention",
                    "reason": "达到协作回合预算，已保留当前稿。",
                }
            }
        number = state["turns"] + 1
        sequence = start["sequence"] + number
        folder = out / "turns" / uuid.uuid4().hex
        transcript = out / "roles" / actor / "session.jsonl"
        if folder.resolve() != folder or transcript.resolve() != transcript:
            raise ValueError("角色目录不合法。")
        folder.mkdir(mode=0o700, parents=True)
        # Only a voluntary handoff in this graph invocation can carry the
        # submitter's own read. Never restore it from a message or disk cursor.
        prior = state["delivery_revision"] if actor == spec["delivery"]["by"] else None
        turn_spec = {**spec, "delivery_revision": prior}
        control = Control(project, turn_spec, actor, folder)
        prompt = _prompt(spec, state["message"], actor)
        if prior is not None:
            deliver = (
                "workflow.deliver"
                if spec["agents"][actor].get("grouped")
                else "deliver"
            )
            prompt += f"\n交接前已核对修订 {prior}。若版本未变可直接 {deliver}()，编辑或复核前仍需读稿。"
        if budget - number <= 2:
            prompt += (
                f"\n本次节点在你之后还可开启 {budget - number} 个协作回合，请考虑收尾。"
            )
        emit(
            {
                "event": "turn",
                "turn_id": folder.name,
                "agent": actor,
                "node": spec["node_id"],
                "sequence": sequence,
            }
        )

        def audit(event, **fields):
            emit(
                {
                    "event": event,
                    "_archive_only": True,
                    "node": spec["node_id"],
                    "agent": actor,
                    "turn_id": folder.name,
                    **fields,
                }
            )

        def call(name, /, **args):
            # The deterministic test driver uses the same audit format as Pi.
            meta = {
                "call_id": uuid.uuid4().hex,
                "tool": f"mcp__harness_control__{name}",
            }
            audit("tool_call", **meta, args=args)
            started = monotonic()
            try:
                result = control.call(name, **args)
            except Exception as exc:
                audit("tool_result", **meta, ok=False, result={"error": str(exc)})
                raise
            audit(
                "tool_result",
                **meta,
                ok=result.get("ok", False),
                result=result,
                duration_ms=round(1000 * (monotonic() - started)),
            )
            return result

        reason = "未收到回执，工作稿已保留。"
        try:
            if driver is None:
                reason = run_pi(
                    root, control, prompt, transcript, sequence, emit, audit, stopped
                )
            else:
                # Offline scripted drivers replay fixed protocols written before
                # check_next existed; satisfy the light exit check on their behalf
                # without adding audit events. Pi turns are never auto-checked.
                def scripted(name, /, **args):
                    if name in ("send", "deliver", "pause"):
                        control.call("check_next")
                    return call(name, **args)

                # The offline driver does not receive Pi's system section.
                if (
                    spec["agents"][actor].get("grouped")
                    and "read_source" in spec["agents"][actor]["controls"]
                ):
                    extra = []
                    if spec.get("annotations"):
                        extra.append(
                            annotations.instruction(spec["annotations"], True)
                        )
                    if spec.get("revision_notes"):
                        extra.append(
                            revision.instruction(spec["revision_notes"], True)
                        )
                    if extra:
                        prompt = "\n".join([*extra, prompt])
                driver(actor, prompt, scripted)
        except Exception as exc:
            if driver is not None:
                raise
            reason = str(exc)[:800]
        finally:
            (folder / "closed").touch()
        if control.rejections.is_file():
            for line in control.rejections.read_text(encoding="utf-8").split("\n"):
                if not line:
                    continue
                emit(
                    {
                        "event": "rejected",
                        "agent": actor,
                        "turn_id": folder.name,
                        **json.loads(line),
                    }
                )
        # A durable project receipt is authoritative even on lost MCP / Pi replies.
        if record := accepted():
            return {"result": record}
        if not control.submission.exists():
            if stopped():
                return {"result": {"status": "paused", "reason": "用户暂停。"}}
            if isinstance(reason, BudgetStop):
                target = _return_to(spec, state) if number < budget else None
                if target:
                    message = _return_note(spec, actor, target, reason)
                    next_turn = dict(
                        actor=target, message=message, sender=actor, recovered=True
                    )
                    atomic_json(cursor, {**next_turn, "sequence": sequence})
                    emit(
                        {
                            "event": "budget_handoff",
                            "turn_id": folder.name,
                            "agent": actor,
                            "node": spec["node_id"],
                            "to": target,
                            "reason": reason.reason,
                            "sequence": sequence,
                            "message": f"{actor} 达到角色限制，工作稿已保留，由 {target} 接手核对。",
                        }
                    )
                    return {**next_turn, "turns": number, "delivery_revision": None}
                reason = f"{actor} 达到角色限制（{reason.reason}），没有可用的预算回交机会，工作稿已保留。"
            return {
                "result": {
                    "status": "needs_attention",
                    "reason": reason,
                }
            }
        action = load_json(control.submission)
        if action["actor"] != actor:
            raise ValueError("回执身份不匹配。")
        if action["tool"] == "pause":
            atomic_json(
                cursor,
                {
                    "actor": actor,
                    "message": action["reason"],
                    "sequence": sequence,
                    "sender": state["sender"],
                    "recovered": state["recovered"],
                },
            )
            return {"result": {"status": "waiting_input", "reason": action["reason"]}}
        if action["tool"] != "send" or action["to"] not in agents[actor].get(
            "contacts", []
        ):
            raise ValueError("不允许的消息目标。")
        message = f"来自 {actor} 的消息：{action['message']}"
        atomic_json(
            cursor,
            {
                "actor": action["to"],
                "message": message,
                "sequence": sequence,
                "sender": actor,
                "recovered": state["recovered"],
            },
        )
        emit(
            {
                "event": "send",
                "turn_id": folder.name,
                "agent": actor,
                "to": action["to"],
                "message": action["message"],
            }
        )
        return {
            "actor": action["to"],
            "message": message,
            "turns": number,
            "sender": actor,
            "delivery_revision": (
                action.get("delivery_revision")
                if actor == spec["delivery"]["by"]
                else state["delivery_revision"]
            ),
        }

    graph = StateGraph(State)
    for actor, name in names.items():
        graph.add_node(name, turn)
        allowed = {names[c]: names[c] for c in agents[actor].get("contacts", [])}
        graph.add_conditional_edges(
            name,
            lambda st: END if st["result"] else names[st["actor"]],
            {**allowed, END: END},
        )
    graph.set_entry_point(names[start["actor"]])
    initial: State = {
        "actor": start["actor"],
        "message": start["message"],
        "turns": 0,
        "sender": start.get("sender", ""),
        "recovered": start.get("recovered", False),
        "delivery_revision": None,
        "result": {},
    }
    final = graph.compile().invoke(initial, {"recursion_limit": budget + 3})
    return final["result"]
