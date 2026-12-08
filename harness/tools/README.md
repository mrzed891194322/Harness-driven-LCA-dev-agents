# harness/tools

| 路径 | 角色 |
| --- | --- |
| `<plugin-id>/` | tool plugin（`.mcp.json`、可选 `.claude-plugin/`、`harness.yaml`、`skills/`…） |
| `shared/` | 共享库（非 plugin） |
| `skills/` | 产品技能短名（非 plugin） |
| `_adapter/` | plugin → `mcp_bindings` / skill 路径适配层（非 plugin） |

节点用 `tools.plugins: [<plugin-id>]`。交卷 `lca_harness` 由宿主绑定。包内布局借鉴 Claude Code plugin 规范。
