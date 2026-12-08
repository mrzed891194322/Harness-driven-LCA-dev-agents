# 注册工具与技能

## 推荐：Claude Code plugin（新工具）

在 `harness/tools/plugins/<id>/` 按 [Claude Code plugin](https://code.claude.com/docs/en/plugins/overview) 官方布局写包（本仓本地加载，不做 marketplace）：

- 可选 `.claude-plugin/plugin.json`（有则 `name` 必填，kebab-case）
- 根目录 `.mcp.json`（`mcpServers`；路径用 `${CLAUDE_PLUGIN_ROOT}`）
- `skills/<name>/SKILL.md`
- **Harness 权限补充**写在同目录 `harness.yaml`（`readonly_tools` / `write_tools` / `deny_tools` / `tool_timeout_sec`），不要写进 `plugin.json`

节点挂载：

```yaml
tools:
  plugins: [bom-claims-check]
  mcp_allow:
    bom_claims_check: [check_claims]  # 可选白名单；键是 .mcp.json 的 server 名
```

适配层 `harness/tools/claude_plugin/` 把 plugin 展开成现有 `SessionLaunchSpec.mcp_bindings` + skill 路径注入；**不**新开第三条工具运行时。`${CLAUDE_PLUGIN_ROOT}` / `${CLAUDE_PLUGIN_DATA}` / `${CLAUDE_PROJECT_DIR}` 在进 pi 前展开为绝对路径（env 里残留 `$` 会被拒）。

工具名前缀：Claude Code 侧是 `mcp__plugin_<plugin>_<server>__<tool>`；本 harness/pi 绑定键用 `.mcp.json` 的 server 名，工具 id 保持 `mcp__<server>__<tool>`，以便 `mcp_allow` 与就绪检查不漂移。

暂不支持：hooks / commands / agents；HTTP/SSE MCP（`McpBinding` 仍 stdio-only）。

示例与迁移说明见 `.local/dev-docs/code-dev/claude-plugin-tools.md`、`docs/architecture/MCP_TOOLS.md`。

## 兼容：旧 MCP 目录

在 `harness/tools/mcp/<id>/v5.yaml` 声明 id、contract_version、command 与 args。按实际能力列 readonly_tools、write_tools、deny_tools、lifecycle_tools；binding、host_env 与 requires 分别描述绑定来源、宿主传入环境与启动前置条件。参考现网 lca_harness、control_openlca，复用 `harness/tools/shared/`。评测另有 bom_claims_check、pcfbench_ecoinvent、pcfbench_picklist_check。

同一 agent **不要**对同一 server 同时写 `tools.mcp` 与 `tools.plugins`（配置校验会拒绝）。

lca_harness 的 spec_inspect / spec_validate 是只读工具，spec_scaffold / spec_render 按权限写入，submit 是交卷工具（宿主绑定，不进 Claude plugin）。审核与中间结果角色只获本轮允许的工具和目录。产品技能短名解析到 `harness/tools/skills/<name>/SKILL.md`；评测节点用 `.benchmark/{bom,lci}/harness/tools/skills/<name>`。plugin 内 skills 由适配层自动注入路径与只读权限。
