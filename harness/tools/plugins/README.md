# harness/tools/plugins

按 [Claude Code plugin](https://code.claude.com/docs/en/plugins/overview) 官方布局存放工具包。

Harness **不**接 Claude marketplace；只从本目录本地加载。

适配层：`harness/tools/claude_plugin/` → 展开为现有 `mcp_bindings` + skill 提示词路径。

权限补充写在各 plugin 的 `harness.yaml`，不要写进 `plugin.json`。

尚未支持：hooks / commands / agents；HTTP MCP（仅 stdio）。
