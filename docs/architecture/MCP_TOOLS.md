# 工作流 MCP 工具

## Tool plugins

工具 plugin 放在 `harness/tools/<id>/`（目录与节点 `tools.plugins` 引用同 id；包内布局借鉴 Claude Code plugin 规范：`.mcp.json` / 可选 `.claude-plugin` / `SKILL.md`）。适配层 `harness/tools/_adapter/` 展开为现有 `mcp_bindings` + skill 路径（stdio-only）。权限补充见各包 `harness.yaml`。工具 id 为 `mcp__<server>__*`（server 名来自 `.mcp.json`）。旧 `harness/tools/mcp/` 与 `tools.mcp` 已移除；交卷仍由宿主绑定 `lca_harness`。


## control_openlca

节点通过 `tools.plugins: [control_openlca]` 绑定 openLCA IPC 工具（`harness/tools/control_openlca/`）。`readonly_tools` 声明查询、导入预检与读回工具，`write_tools` 声明导入和计算工具。宿主按角色绑定和节点授权下发可见工具。`cleanup_output` 仅供宿主使用。

## lca_harness

每个工作回合的 `submit` 按宿主绑定的出口校验并记录交卷。`spec_inspect` 查看规格，`spec_validate` 只读自检。写者可按槽位声明获得 `spec_scaffold` 创建骨架及 `spec_render` 渲染派生产物的权限。

## 评测 MCP

评测节点可按 YAML 绑定 `bom_claims_check` 核查 BOM 声明，`pcfbench_ecoinvent` 查询背景数据集，`pcfbench_picklist_check` 核查候选清单。

## openLCA project category (single constant)

`harness/tools/shared/control_openlca/category.py` defines `OPENLCA_PROJECT_CATEGORY = "202606-harness-agent-LCA"` and
`locked_category()`. The three former `PROJECT_ROOT.name` derivations (`mcp/control_openlca/main.py`,
`mcp/control_openlca/workflow_mcp.py`, `shared/control_openlca/cleanup_service.py`) and the copy in `attempt_cleanup.py`
all use it (since C3). The checkout folder name no longer matters (test `t_v5/test_category_constant.py`).
