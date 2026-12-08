# 工作流 MCP 工具

## Claude Code plugins（推荐新工具）

新工具按 Claude Code 官方 plugin 布局放在 `harness/tools/plugins/<id>/`。节点用 `tools.plugins` 引用；适配层 `harness/tools/claude_plugin/` 展开为现有 `mcp_bindings` + skill 路径（stdio-only）。权限补充见各包 `harness.yaml`。工具 id 仍为 `mcp__<server>__*`（server 名来自 `.mcp.json`），与 Claude 的 `mcp__plugin_...` 前缀不同，见 `.local/dev-docs/code-dev/claude-plugin-tools.md`。

旧路径 `tools.mcp` + `harness/tools/mcp/<id>/v5.yaml` 继续可用；同一 agent 不可对同一 server 混用两种声明。

## control_openlca

节点通过 `harness/tools/mcp/control_openlca/v5.yaml` 绑定 openLCA IPC 工具。`readonly_tools` 声明查询、导入预检与读回工具，`write_tools` 声明导入和计算工具。宿主按角色绑定和节点授权下发可见工具。`cleanup_output` 仅供宿主使用。

## lca_harness

每个工作回合的 `submit` 按宿主绑定的出口校验并记录交卷。`spec_inspect` 查看规格，`spec_validate` 只读自检。写者可按槽位声明获得 `spec_scaffold` 创建骨架及 `spec_render` 渲染派生产物的权限。

## 评测 MCP

评测节点可按 YAML 绑定 `bom_claims_check` 核查 BOM 声明，`pcfbench_ecoinvent` 查询背景数据集，`pcfbench_picklist_check` 核查候选清单。

## openLCA project category (single constant)

`harness/tools/shared/control_openlca/category.py` defines `OPENLCA_PROJECT_CATEGORY = "202606-harness-agent-LCA"` and
`locked_category()`. The three former `PROJECT_ROOT.name` derivations (`mcp/control_openlca/main.py`,
`mcp/control_openlca/workflow_mcp.py`, `shared/control_openlca/cleanup_service.py`) and the copy in `attempt_cleanup.py`
all use it (since C3). The checkout folder name no longer matters (test `t_v5/test_category_constant.py`).
