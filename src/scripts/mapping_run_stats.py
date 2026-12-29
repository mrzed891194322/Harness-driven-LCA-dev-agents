"""Aggregate one mapping run from its full host journal. Never export payloads."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = "unknown"
CONTROL = {
    "read": "读取",
    "edit": "编辑",
    "validate": "预检",
    "inspect_schema": "inspect_schema",
    "send": "主动交接",
    "shared_read": "共享读取",
    "shared_write": "共享新建",
    "map_record": "map_record",
    "map_candidates": "map_candidates",
    "map_select": "map_select",
    "map_defer": "map_defer",
    "map_item": "map_item",
    "map_summary": "map_summary",
    "deliver": "交卷",
}
LOOKUP = {
    "health_check",
    "query_descriptors",
    "query_descriptors_batch",
    "get_process_details",
    "get_flow_providers",
    "validate_providers_batch",
    "inspect_provider",
}
STATUS = {"committed", "needs_attention", "paused", "waiting_input", "setup_error"}


def _operation(name: str) -> str:
    match name.split("__"):
        case ["mcp", "harness_control", action]:
            return CONTROL.get(action, "")
        case ["mcp", "control_openlca", action] if action in LOOKUP:
            return "查库"
        case ["mcp", "calculation", "evaluate" | "convert"]:
            return "计算"
    return ""


def _payload(event: dict) -> dict:
    result = event.get("result")
    if isinstance(result, str) and result.lstrip().startswith(("{", "[")):
        try:
            result = json.loads(result)
        except ValueError:
            result = None
    if isinstance(result, list):
        result = next((x for x in result if isinstance(x, dict) and "ok" in x), {})
    return result if isinstance(result, dict) else {}


def _outcome(
    event: dict, obj: dict
) -> tuple[bool | None, bool | None, bool | None, bool]:
    """A successful MCP response can still contain valid=false or ok=false."""
    ok, valid, accepted = (
        obj.get(k) if isinstance(obj.get(k), bool) else None
        for k in ("ok", "valid", "accepted")
    )
    if event.get("ok") is False or accepted is False:
        ok = False
    receipt = bool(
        re.fullmatch(r"provider_[0-9a-f]{24}", str(obj.get("provider_receipt_id")))
    )
    return ok, valid, accepted, receipt


def _elapsed(start, end):
    try:
        seconds = (
            datetime.fromisoformat(end) - datetime.fromisoformat(start)
        ).total_seconds()
        return round(seconds, 3) if seconds >= 0 else UNKNOWN
    except (TypeError, ValueError, OverflowError):
        return UNKNOWN


def summarize(root: Path, project: str, run_id: str) -> dict:
    if (
        not re.fullmatch(r"[\w-][\w.@-]*", project)
        or len(project.encode()) > 200
        or not re.fullmatch(r"[a-f0-9]{32}", run_id)
    ):
        raise ValueError("项目或运行编号无效")
    path = (
        root.resolve()
        / ".local"
        / "projects"
        / project
        / "runs"
        / run_id
        / "logs.jsonl"
    )
    if path.resolve() != path or not path.is_file():
        raise ValueError("未找到该运行的独立日志文件")

    # Store only the compact outcome of each call. The provider's own ID can repeat.
    calls, outcomes, turns = {}, {}, {}
    model_counts = {}
    hints = recoveries = 0
    marks = {
        k: set()
        for k in (
            "工具明确拒权数",
            "自动单位换算数",
            "未授权工具拦截数",
            "主稿自动读取数",
        )
    }
    status, start, end = UNKNOWN, None, None
    complete, last = True, None
    with path.open("rb") as stream:
        for n, raw in enumerate(stream, 1):
            try:
                e = json.loads(raw)
            except ValueError:
                complete = False
                break
            if (
                not isinstance(e, dict)
                or e.get("project_id") != project
                or e.get("run_id") != run_id
                or e.get("workflow") != "mapping"
            ):
                raise ValueError("日志不属于指定映射任务")
            kind = e.get("type")
            if (
                e.get("seq") != n
                or last == "run_end"
                or (kind == "run_start") != (n == 1)
            ):
                complete = False
            last = kind
            turn = e.get("turn_id")
            if kind == "run_start":
                start = e.get("time")
            elif kind == "run_end":
                end = e.get("time")
                if e.get("status") in STATUS:
                    status = e["status"]
            elif kind == "turn":
                actor = e.get("agent")
                if not turn or not actor:
                    complete = False
                turns[turn] = (
                    actor if actor in ("editor", "search", "reviewer") else "其他"
                )
            elif kind == "budget_hint":
                hints += 1
            elif kind == "budget_handoff":
                recoveries += 1
            elif kind == "model_end" and type(e.get("tool_calls")) is int:
                # Compare with outcomes; this aggregate is not an extra event per call.
                model_counts[turn] = e["tool_calls"]
            elif kind in ("tool_call", "tool_result"):
                key = (turn, e.get("call_id"))
                name = e.get("tool")
                if turn not in turns or not key[1] or not isinstance(name, str):
                    complete = False
                    continue
                if kind == "tool_call":
                    if calls.setdefault(key, name) != name:
                        complete = False
                else:
                    payload = _payload(e)
                    result = _outcome(e, payload)
                    if result[0] is False:
                        if e.get("blocked") is True:
                            marks["未授权工具拦截数"].add(key)
                        elif payload.get("code") == "permission_denied":
                            marks["工具明确拒权数"].add(key)
                    elif result[0] and name.startswith("mcp__harness_control__map_"):
                        if payload.get("auto_read") is True:
                            marks["主稿自动读取数"].add(key)
                        if name == "mcp__harness_control__map_select" and payload.get(
                            "auto_conversion"
                        ):
                            marks["自动单位换算数"].add(key)
                    if (
                        calls.get(key) != name
                        or outcomes.setdefault(key, result) != result
                    ):
                        complete = False
            # A tool preview, rejected or delivery event must not count again.

    complete = complete and last == "run_end"
    per_turn = Counter(turn for turn, _ in outcomes)
    if any(per_turn[turn] != count for turn, count in model_counts.items()):
        complete = False
    if status == "committed" and "mcp__harness_control__deliver" not in calls.values():
        complete = False
    counts = Counter()
    uncertain = set()
    for key, name in calls.items():
        label = _operation(name)
        if not label:
            continue
        counts[label + "调用数"] += 1
        ok, valid, accepted, receipt = outcomes.get(key, (None, None, None, False))
        if ok is False:
            counts[label + "失败数"] += 1
        elif ok is None:
            uncertain.add(label + "失败数")
        if label == "预检":
            if valid is False:
                counts["预检未通过数"] += 1
            elif ok is not False and valid is None:
                uncertain.add("预检未通过数")
        if label == "交卷":
            if accepted is False:
                counts["交卷拒收数"] += 1
            elif accepted is None:
                uncertain.add("交卷拒收数")
        if name == "mcp__control_openlca__inspect_provider":
            counts["inspect_provider次数"] += 1
            if ok and receipt:
                counts["成功供方回执数"] += 1
            elif ok is not False:
                uncertain.add("成功供方回执数")

    fields = [
        label + suffix
        for label in (*CONTROL.values(), "查库", "计算")
        for suffix in ("调用数", "失败数")
    ]
    fields += ["预检未通过数", "交卷拒收数", "inspect_provider次数", "成功供方回执数"]
    counts["缺少返回数"] = len(calls.keys() - outcomes.keys())
    counts["协作回合数"] = len(turns)
    fields += ["缺少返回数", "协作回合数"]
    counts["回合提醒数"] = hints
    counts["预算回交数"] = recoveries
    fields.extend(["回合提醒数", "预算回交数"])
    counts.update({k: len(v) for k, v in marks.items()})
    fields.extend(marks)
    if counts["缺少返回数"]:
        uncertain.update(marks)
    export = {
        "预检失败数": "预检调用故障数",
        "预检未通过数": "预检失败数",
        "查库调用数": "Agent查库调用数",
    }
    return {
        "运行ID": run_id,
        "运行结局": status if complete else UNKNOWN,
        "日志结构检查": "通过" if complete else "待核",
        "运行秒数": _elapsed(start, end) if complete else UNKNOWN,
        "实际参与角色": ",".join(dict.fromkeys(turns.values()))
        if complete and turns
        else UNKNOWN,
        **{
            export.get(k, k): counts[k] if complete and k not in uncertain else UNKNOWN
            for k in fields
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="从完整运行日志导出单次映射统计。不导出项目名、原件、参数或回包。",
        epilog=(
            "预检失败数只计 validate 返回 valid=false，预检调用故障数仅计调用故障。"
            "交卷拒收数只计 deliver 返回 accepted=false，包含在交卷失败数内。"
            "查库含角色发起的连接检查，批量调用只计一次。读取和编辑指 read 和 edit，"
            "各映射动作、主动交接与预算回交分别统计。缺失的结果按 unknown 处理。"
        ),
    )
    parser.add_argument("--project", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--csv", type=Path, help="另存新的 CSV，已有文件不覆盖")
    args = parser.parse_args(argv)
    try:
        row = summarize(ROOT, args.project, args.run_id)
        if args.csv:
            with args.csv.open("x", newline="", encoding="utf-8-sig") as out:
                writer = csv.DictWriter(out, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)
    except (ValueError, TypeError, OSError, RuntimeError):
        print(
            "请核对本机映射项目、运行编号、完整日志及未使用的输出文件名。",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(row, ensure_ascii=False, indent=2))
    return 0 if UNKNOWN not in row.values() else 1


if __name__ == "__main__":
    raise SystemExit(main())
