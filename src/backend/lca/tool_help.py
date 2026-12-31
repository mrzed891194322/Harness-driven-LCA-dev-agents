"""The manual index is small and static. Only a selected page is read from disk."""

from pathlib import Path

_TOOLS = Path(__file__).resolve().parents[3] / "harness" / "tools"
_MAX_BYTES = 8192

# A grouped operation can expose different arguments on different turns.
# Check the same descriptor as the dispatcher, including bound read targets.
_SCHEMA = {
    "read": ("read", "revision", "读取主稿、定位与续读"),
    "receipt": ("read", "calculation_id", "按编号读取回执"),
    "inspect": ("inspect_schema", None, "查字段与试填"),
    "validate": ("validate", None, "理解校验结果"),
    "edit": ("edit", None, "修改主稿或指定行"),
    "batch_edit": ("edit", "items", "批量新增前景清单行"),
    "process": ("edit", "process", "登记工序与内部流转"),
    "factor_analysis": ("edit", "factor_analysis", "按直接因子分析"),
    "system_result": ("edit", "system_result", "采用系统求解结果"),
    "set_summary": ("set_summary", None, "写入参考流与覆盖情况"),
    "declare_no_data": ("declare_no_data", None, "声明无可用资料"),
    "add_flows": ("add_flows", None, "登记原件直接流"),
    "add_observations": ("add_observations", None, "登记其他基准原始流"),
    "add_parameters": ("add_parameters", None, "登记无流向参数"),
    "add_missing": ("add_missing", None, "登记缺量流"),
    "add_missing_observations": ("add_missing_observations", None, "登记缺量原始流"),
    "add_missing_parameters": ("add_missing_parameters", None, "登记缺量参数"),
    "add_grouped_flows": ("add_grouped_flows", None, "一次提交汇总与分项"),
    "add_grouped_subtotal": ("add_grouped_subtotal", None, "一次提交小计与分项"),
    "group_items": ("group_items", None, "把已有行标为汇总和分项"),
    "adopt_calculated_flow": ("adopt_calculated_flow", None, "采用计算回执登记流"),
    "adopt_calculated_observation": (
        "adopt_calculated_observation",
        None,
        "采用计算回执登记原始流",
    ),
    "adopt_calculated_parameter": (
        "adopt_calculated_parameter",
        None,
        "采用计算回执登记参数",
    ),
    "add_derived_flow": ("add_derived_flow", None, "登记手工推算流"),
    "add_derived_observation": ("add_derived_observation", None, "登记手工推算原始流"),
    "add_derived_parameter": ("add_derived_parameter", None, "登记手工推算参数"),
    "correct_item": ("correct_item", None, "为已登记行追加更正"),
    "remove_item": ("remove_item", None, "删除未引用草稿行"),
}
_CALCULATION = {
    "evaluate": ("evaluate", "按公式计算"),
    "variables": ("evaluate", "变量、单位与来源"),
    "convert": ("convert", "换算同量纲单位"),
}
# These pages teach schema.edit. Hide them unless the role actually receives edit.
_EDIT_GUIDES = frozenset(
    {"edit", "batch_edit", "process", "factor_analysis", "system_result"}
)
_NARROW = frozenset(
    {
        "set_summary",
        "declare_no_data",
        "add_flows",
        "add_observations",
        "add_parameters",
        "add_missing",
        "add_missing_observations",
        "add_missing_parameters",
        "add_grouped_flows",
        "add_grouped_subtotal",
        "group_items",
        "adopt_calculated_flow",
        "adopt_calculated_observation",
        "adopt_calculated_parameter",
        "add_derived_flow",
        "add_derived_observation",
        "add_derived_parameter",
        "correct_item",
        "remove_item",
    }
)


def catalog(role: dict, tools: dict) -> dict:
    schema = {
        topic: title
        for topic, (op, field, title) in _SCHEMA.items()
        if op in tools
        and (not field or field in tools[op]["inputSchema"]["properties"])
    }
    if "edit" not in tools:
        schema = {
            topic: title
            for topic, title in schema.items()
            if topic not in _EDIT_GUIDES
        }
    calculation = {
        topic: title
        for topic, (op, title) in _CALCULATION.items()
        if f"calculation.{op}" in role.get("tools", [])
    }
    groups = {"schema": schema, "calculation": calculation}
    return {name: topics for name, topics in groups.items() if topics}


def read(index: dict, tool: str, topic: str | None = None) -> dict | None:
    """Return None for any out-of-scope key. Never resolve a user-supplied path."""
    if tool not in index:
        return None
    if topic is None:
        return {"ok": True, "tool": tool, "topics": index[tool]}
    if topic not in index[tool]:
        return None
    path = _TOOLS / tool / "docs" / f"{topic}.md"
    try:
        if path.resolve(strict=True) == path and path.is_file():
            with path.open("rb") as stream:
                data = stream.read(_MAX_BYTES + 1)
            if len(data) <= _MAX_BYTES and (text := data.decode("utf8").strip()):
                return {"ok": True, "tool": tool, "topic": topic, "text": text}
    except (OSError, RuntimeError, UnicodeError):
        pass
    return {"ok": False, "error": "该主题的手册暂不可用。"}


def edit_topic(args: dict) -> str:
    if "items" in args:
        return "batch_edit"
    if "transfer" in args or "process" in args:
        return "process"
    for key in ("factor_analysis", "system_result"):
        if key in args:
            return key
    return "edit"


def action_topic(name: str) -> str | None:
    """Point a failed narrow write at its own help page, never at schema.edit."""
    return name if name in _NARROW else None
