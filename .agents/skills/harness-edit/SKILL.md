---
name: harness-edit
description: 按用户提供的资料新增或修改规格、工具、规则、工作流和角色，明确契约后编写并运行门禁。
---

# 装配 harness

1. 先从指令和资料提炼契约。有缺项时一次问清：规格需要交付形态、槽位路径、派生渲染和 block/warn；工作流需要 requires、produces、角色拓扑和规则/工具/技能；工具需要 MCP 或 SKILL.md、读写边界和前置条件；规则需要作用范围、注入条件及与 machine schema 的分工。已有完整资料就复述关键约定并开始。
2. 只打开对应参考：[规格](references/specs.md)、[工具](references/tools.md)、[Claude plugin](references/claude-plugins.md)、[工作流](references/workflow.md)、[规则](references/rules.md)、[计划与资料](references/knowledge.md)、[设置](references/settings.md)。复杂编排推荐三件套，稳定的两角色正式节点按既有 flow 运行。
3. 从仓根运行 `npm run doctor` 和 `uv run python src/scripts/dev/lint_spec_checks.py`、`uv run python src/scripts/dev/lint_spec_completeness.py`、`uv run python src/scripts/dev/lint_spec_neutrality.py`；用临时工作区跑对应的 pytest，注入变更另验精确快照。
