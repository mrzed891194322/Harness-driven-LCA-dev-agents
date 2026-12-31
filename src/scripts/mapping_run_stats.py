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
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = "unknown"
CONTROL = {
    "read": "读取",
    "edit": "编辑",
    "validate": "预检",
    "inspect_schema": "inspect_schema",
    "send": "主动交接",
    "help": "查阅手册",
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
# Keep the historical denominator. map_item is reported separately.
MAPPING = ("map_record", "map_candidates", "map_select", "map_defer", "map_summary")
MAP_FAILURES = (
    "映射参数不符数",
    "映射行未找到数",
    "映射其他工具返回失败数",
    "映射权限拦截数",
    "映射重复拦截数",
    "映射取消数",
    "映射未分类失败数",
)
VERDICTS = {v: f"复核{v}数" for v in ("checked", "disputed", "uncertain")}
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


def _historical_name(name: str) -> str:
    """Compare historical and grouped calls without modifying the journal."""
    match name.split("__"):
        case ["mcp", "reader", "read"]:
            return "mcp__harness_control__read"
        case ["mcp", "schema", action]:
            return "mcp__harness_control__" + (
                "inspect_schema" if action == "inspect" else action
            )
        case ["mcp", "workflow", action]:
            return "mcp__harness_control__" + action
        case ["mcp", "mapping", action]:
            return "mcp__harness_control__map_" + action
        case ["mcp", "openlca", action]:
            return "mcp__control_openlca__" + action
    return name


def _operation(name: str) -> str:
    match name.split("__"):
        case ["mcp", "harness_control", "review"]:
            return "复核"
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


class Outcome(NamedTuple):
    ok: bool | None = None
    valid: bool | None = None
    accepted: bool | None = None
    receipt: bool = False
    verdict: str = ""
    failure: str = ""


def _mapping_failure(event: dict, obj: dict) -> str:
    # Only protocol identifiers and Pi's exact cancellation signal are trusted.
    if event.get("blocked") is True or obj.get("code") == "permission_denied":
        return "映射权限拦截数"
    if obj.get("code") == "invalid_arguments":
        return "映射参数不符数"
    if obj.get("code") == "mapping_row_missing":
        return "映射行未找到数"
    raw = event.get("result")
    if raw == "Operation aborted":
        return "映射取消数"
    if isinstance(raw, str) and raw.startswith(
        ("same_tool_limit:", "same_tool_limit_soft:")
    ):
        return "映射重复拦截数"
    return "映射其他工具返回失败数" if obj.get("ok") is False else "映射未分类失败数"


def _outcome(event: dict, obj: dict) -> Outcome:
    """A successful MCP response can still contain valid=false or ok=false."""
    ok, valid, accepted = (
        obj.get(k) if isinstance(obj.get(k), bool) else None
        for k in ("ok", "valid", "accepted")
    )
    if event.get("ok") is False or accepted is False or event.get("blocked") is True:
        ok = False
    receipt = bool(
        re.fullmatch(r"provider_[0-9a-f]{24}", str(obj.get("provider_receipt_id")))
    )
    review = obj.get("review")
    verdict = review.get("verdict") if isinstance(review, dict) else None
    return Outcome(
        ok,
        valid,
        accepted,
        receipt,
        VERDICTS.get(verdict, "") if isinstance(verdict, str) else "",
        _mapping_failure(event, obj)
        if ok is False and _operation(event["tool"]) in MAPPING
        else "",
    )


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
    calls, outcomes, turns, aliases = {}, {}, {}, {}
    workflow = None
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
            if n == 1 and isinstance(e, dict):
                node = e.get("workflow")
                schemas = e.get("schema_digests")
                # Older journals can lack the frozen output schema.
                if (schemas is None and node == "mapping") or (
                    isinstance(schemas, dict) and list(schemas) == ["mapping"]
                ):
                    workflow = node
            if (
                not isinstance(e, dict)
                or not isinstance(workflow, str)
                or not workflow
                or e.get("project_id") != project
                or e.get("run_id") != run_id
                or e.get("workflow") != workflow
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
                if not turn or not isinstance(actor, str) or not actor:
                    complete = False
                    continue
                if actor not in ("editor", "search", "reviewer"):
                    actor = aliases.setdefault(actor, f"agent_{len(aliases) + 1}")
                turns[turn] = actor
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
                name = _historical_name(name)
                e = {**e, "tool": name}
                if kind == "tool_call":
                    if calls.setdefault(key, name) != name:
                        complete = False
                else:
                    payload = _payload(e)
                    result = _outcome(e, payload)
                    if result.ok is False:
                        if e.get("blocked") is True:
                            marks["未授权工具拦截数"].add(key)
                        elif payload.get("code") == "permission_denied":
                            marks["工具明确拒权数"].add(key)
                    elif result.ok and name.startswith("mcp__harness_control__map_"):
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
        result = outcomes.get(key, Outcome())
        ok = result.ok
        if ok is False:
            counts[label + "失败数"] += 1
        elif ok is None:
            uncertain.add(label + "失败数")
        if label in MAPPING or label == "查库":
            group = "查库" if label == "查库" else "映射"
            if ok is False:
                counts[group + "已知失败数"] += 1
                if result.failure:
                    counts[result.failure] += 1
            elif ok is None:
                counts[group + "结果未知数"] += 1
        if label == "复核" and ok is not False:
            if ok:
                counts["复核成功数"] += 1
            else:
                uncertain.add("复核成功数")
            if ok and result.verdict:
                counts[result.verdict] += 1
            else:
                uncertain.update(VERDICTS.values())
        if label == "预检":
            if result.valid is False:
                counts["预检未通过数"] += 1
            elif ok is not False and result.valid is None:
                uncertain.add("预检未通过数")
        if label == "交卷":
            if result.accepted is False:
                counts["交卷拒收数"] += 1
            elif result.accepted is None:
                uncertain.add("交卷拒收数")
        if name == "mcp__control_openlca__inspect_provider":
            counts["inspect_provider次数"] += 1
            if ok and result.receipt:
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
    fields += [
        "复核调用数",
        "复核失败数",
        "复核成功数",
        *VERDICTS.values(),
        "映射已知失败数",
        *MAP_FAILURES,
        "映射结果未知数",
        "查库已知失败数",
        "查库结果未知数",
    ]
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
            "复核按成功登记的 verdict 分列，有异议也属登记成功。"
            "映射分项沿用五项操作口径，不含 map_item。拦截和取消计入已知失败。"
            "映射、查库已知失败不含结果未知的调用。自定义角色按本次出场顺序匿名。"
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
