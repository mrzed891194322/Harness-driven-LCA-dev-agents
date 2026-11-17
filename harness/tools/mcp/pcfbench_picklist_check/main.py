# ruff: noqa: E402
"""Thin MCP: read-only picklist name check. Never writes and never decides."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

PROJECT_ROOT = next(
    parent
    for parent in Path(__file__).resolve().parents
    if (parent / "pyproject.toml").is_file()
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from harness.tools.shared.pcfbench_picklist_check.validate import (  # noqa: E402
    check_picklist as _check,
)

_INSTRUCTIONS = (
    "只读清单核对。参数只有题面、候选名和可选交付路径。"
    "不接收预先给定的答案、选项或禁用名单，不读取 truth。"
    "交付名、备选和通用兜底并排返回完整的 reference_product_name、"
    "activity_name 和 product_information。"
    "风险都是待核实，不断言真假，不要求 reject，也不写任何文件。"
)

mcp = MCPServer("pcfbench_picklist_check", instructions=_INSTRUCTIONS)


@mcp.tool(description=_INSTRUCTIONS)
def check_picklist(
    question_text: str = "",
    candidate_names: list[str] | None = None,
    deliverable_path: str = "",
) -> dict[str, Any]:
    return _check(
        question_text=question_text,
        candidate_names=candidate_names,
        deliverable_path=deliverable_path,
    )


if __name__ == "__main__":
    mcp.run()
