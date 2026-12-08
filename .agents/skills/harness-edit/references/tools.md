# 注册工具与技能

## Tool plugin（唯一工具注册入口）

在 `harness/tools/<id>/` 按 tool plugin 包布局写包（本仓本地加载）。包内目录布局借鉴 Claude Code plugin 规范（可选 `.claude-plugin/plugin.json`、根目录 `.mcp.json`、`skills/<name>/SKILL.md`），另加 harness 专用权限文件：

- 可选 `.claude-plugin/plugin.json`（有则 `name` 必填，kebab-case）
- 根目录 `.mcp.json`（`mcpServers`；路径用 `${CLAUDE_PLUGIN_ROOT}`）
- `skills/<name>/SKILL.md`
- **权限补充**写在同目录 `harness.yaml`（`readonly_tools` / `write_tools` / `deny_tools` / `tool_timeout_sec` 等），不要写进 `plugin.json`

节点挂载：

```yaml
tools:
  plugins: [bom_claims_check]
  mcp_allow:
    bom_claims_check: [check_claims]  # 键是 .mcp.json 的 server 名
```

适配层 `harness/tools/_adapter/` 把 plugin 展开成现有 `SessionLaunchSpec.mcp_bindings` + skill 路径注入。发现根目录是 `harness/tools/`，自动跳过 `shared/`、`skills/`、`_adapter/` 以及没有 `.mcp.json` / `.claude-plugin/plugin.json` 的目录。

`${CLAUDE_PLUGIN_ROOT}` / `${CLAUDE_PLUGIN_DATA}` / `${CLAUDE_PROJECT_DIR}` 在进 pi 前展开为绝对路径。

工具名前缀：部分宿主使用 `mcp__plugin_<plugin>_<server>__<tool>`；本 harness/pi 绑定键用 `.mcp.json` 的 server 名，工具 id 保持 `mcp__<server>__<tool>`。

`lca_harness` 交卷插件由宿主绑定，不要写进节点 `tools.plugins`。`harness/tools/shared/` 仍放共享库。

暂不支持：hooks / commands / agents；HTTP/SSE MCP（仅 stdio）。

旧 `tools.mcp` / `harness/tools/mcp/` / `harness/tools/plugins/` 已删除，不要再写。

详见 `docs/architecture/MCP_TOOLS.md`、`.local/dev-docs/code-dev/plugin-tools.md`。
