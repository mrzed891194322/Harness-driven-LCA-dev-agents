# harness/tools

| 路径 | 用途 |
| --- | --- |
| `harness_control/` | 系统工具 server：`send`、`deliver`、`node_status`、`spec_*`（宿主固定挂载，按 agent kind 暴露） |
| `<tool-id>/` | 用户工具包（`.claude-plugin/plugin.json`、`.mcp.json`、`harness.yaml`、可选 `skills/`） |
| `shared/` | 共享库（非工具包） |
| `_adapter/` | 工具包 → `mcp_bindings` / skill 路径适配层（非工具包） |

agent 文件用 `tools: [<tool-id>]` + `allow: [<工具名>]` 显式引用，不支持通配。`harness/tools/skills/` 已删除（D19）。lint：`src/scripts/dev/lint_tool_packages.py`；新建用 `.agents/skills/harness-edit` 的 `templates/tool-package/`。
