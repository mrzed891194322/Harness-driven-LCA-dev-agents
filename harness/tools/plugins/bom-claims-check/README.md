# bom-claims-check（Claude Code plugin）

Claude Code 官方 plugin 布局；由 harness 适配层展开为 `SessionLaunchSpec.mcp_bindings` + skill 路径。

- 清单：`.claude-plugin/plugin.json`
- MCP：`.mcp.json`（`${CLAUDE_PLUGIN_ROOT}` 由适配层展开为绝对路径）
- 权限补充：`harness.yaml`（不上 Claude 清单）
- 入口：`server.py` → 复用 `harness/tools/mcp/bom_claims_check/main.py`

节点引用：

```yaml
tools:
  plugins: [bom-claims-check]
  # 旧写法仍可用：mcp: [bom_claims_check]
```
