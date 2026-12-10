---
name: harness-edit
description: 交互式新建或修改 harness 工具包（harness/tools/<id>/）和工作流包（harness/workflows/<id>/）：按问题清单提问、从模板复制生成到暂存位置、格式校验通过并经用户确认后才保存。产物 spec 与通讯 spec 固定，不在本技能内新建或修改。
---

# 编写工具包与工作流包

范围：只做**工具包**和**工作流包**的新建 / 修改。产物 spec（`harness/specs/` 下 `kind: product`）与通讯 spec（`harness/specs/message/`）固定，不新建、不定制；用户要新 spec、改固定 spec 或改前端时，说明需要单独授权并停下。每个节点 1 个编排者 + ≥1 个子 agent，编排者只通讯（`send`）和交付（`deliver`）。

先判断流程：**新建 / 复制已有包再改 / 修改已有包** × **工具包 / 工作流包**。

1. **交互访谈。** 在对话里小批量提问（每轮 2–4 个），按清单顺序推进：[工具包问题清单](references/interview-tools.md)、[工作流包问题清单](references/interview-workflow.md)。开场先扫描 `harness/tools/`、`harness/workflows/`、`harness/specs/`，把已有工具包 id、工作流包 id、可选产物 spec 列给用户；指令或资料里已说明的项不再问，只在汇总里复述。必填项不代答；可选项用户说「用默认」才用默认，并在汇总里标「默认」。修改流程先读现状，列「现状 → 拟改」，只问要改的项。全部答完给出汇总（每个文件路径 + 关键字段 + 默认项 + 待定项），用户明确确认后才生成。**不问、不改编排者提示词**：编排者文件保持模板原样，只用共用的 `harness/specs/message/prompts/orchestrator.md`。
2. **从模板生成到暂存位置。** 字段参考：[工作流包](references/workflow.md)、[工具包](references/tools.md)、[spec（只读）](references/specs.md)、[规则](references/rules.md)、[计划与资料](references/knowledge.md)、[设置](references/settings.md)。新建时把模板**整套复制**到 `.local/harness-edit-staging/<tool|workflow>/<id>/` 再按答案改：[工作流包模板](templates/workflow-package/workflow.yaml)（另有 [reviewer 备用文件](templates/reviewer-agent/reviewer.yaml)）、[工具包模板](templates/tool-package/harness.yaml)。复制已有包再改时，起点是被复制的包；修改已有包时把目标包整包复制到暂存位置，在副本上改，正式包不动。多节点 / 多子 agent 时复制模板里的节点目录或子 agent 文件再改名；纯技能包删 `.mcp.json`；不要 reviewer 就不复制 reviewer 文件。目标目录已存在即停下询问，不覆盖。新写 MCP server 代码属于代码改动，交代码编写专家，汇总里标「代码待写」。
3. **校验门禁（不通过不保存）。** 在暂存目录上跑：
   - 工作流包：`uv run --no-sync python src/scripts/dev/lint_workflow_packages.py --root .local/harness-edit-staging/workflow/<id>`
   - 工具包：`uv run --no-sync python src/scripts/dev/lint_tool_packages.py --root .local/harness-edit-staging/tool/<id>`（从仓根探测工具清单用 `--probe --only <id>`）
   - 补充：`lint_spec_checks.py`、`lint_spec_completeness.py`、`lint_spec_neutrality.py`（确认没有牵连 spec）

   不通过：把每条报错翻成白话（哪个文件、哪一行、违反什么），按问题清单末尾的「报错 → 问题编号」对照表回到对应问题重新问，只改暂存，再校验；**正式位置此时没有任何新文件**。通过：展示将保存的文件树（修改流程展示逐文件 diff），用户确认后整体复制到 `harness/tools/<id>/` 或 `harness/workflows/<id>/`，再在正式位置复验（同样的 lint + `npm run doctor`）；复验失败就报告并询问是否撤回（撤回需用户同意）。

约束：不改固定 spec，不改其他工具包 / 工作流包（除非用户点名并确认），不删文件，不提交、不推送，不跑实验或批次。校验通过只说明配置格式合法，不代表工具或工作流跑得通。
