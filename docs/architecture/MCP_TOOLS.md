# 工作流 MCP 工具（v6）

## 系统工具：harness_control

`harness/tools/harness_control/` 是宿主固定挂载的系统 server，工具 id 为 `mcp__harness_control__<名>`，按 agent kind 暴露（见 [编排者与子 agent](DELIVERY_PRIMARY_AGENT.md)）：

- `send`：节点内消息（星形：子 agent → 编排者，编排者 → 任一子 agent），可附 `files` 读授权；按 `harness/specs/message` 校验。
- `deliver`：编排者结束节点，`submit` / `blocked` / `failed` / `redo_upstream`；`submit` 触发宿主产物 checks。
- `node_status`：编排者只读查看本节点预算、派工与消息状态。
- `spec_inspect` / `spec_validate`（写者，只读）、`spec_scaffold` / `spec_render`（写者，按槽位声明）。

用户工具包不得声明 `send`/`deliver`/`node_status`（`lint_tool_packages.py`，D20）。harness_control 的 PathGuard 拒绝 MCP 工具写 `runs/`。

## 用户工具包

工具包放在 `harness/tools/<id>/`（`.claude-plugin/plugin.json`、`.mcp.json`、`harness.yaml`、可选 `skills/`；布局借鉴 Claude Code plugin 规范）。适配层 `harness/tools/_adapter/` 展开为 `mcp_bindings` + skill 路径（stdio-only）。agent 文件用 `tools: [<id>]` + `allow: [<工具名>]` 显式列出，工具 id 为 `mcp__<server>__<工具>`（server 名来自 `.mcp.json`）。包结构 lint：`src/scripts/dev/lint_tool_packages.py`。新建工具包用 `.agents/skills/harness-edit` 技能。

## control_openlca

openLCA IPC 工具（`harness/tools/control_openlca/`）。`harness.yaml` 的 `readonly_tools` 声明查询、导入预检与读回工具，`write_tools` 声明导入和计算工具；`cleanup_output` 仅供宿主使用。

## 评测 MCP

评测 agent 可列 `bom_claims_check` 核查 BOM 声明，`pcfbench_ecoinvent` 查询背景数据集，`pcfbench_picklist_check` 核查候选清单。

## openLCA project category (single constant)

`harness/tools/shared/control_openlca/category.py` defines `OPENLCA_PROJECT_CATEGORY = "202606-harness-agent-LCA"` and
`locked_category()`; all control_openlca modules and the host cleanup use it, so the checkout folder name does not matter.
