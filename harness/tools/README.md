# MCP 工具

三个研究节点采用[六组操作和授权](../../docs/zh-CN/architecture/MCP_TOOLS.md)，配置示例见[建模编辑者](../nodes/model/agents/editor.yaml)。角色只获得获准操作。原件只有一个阅读入口。

| 模型看到的组 | 实现 |
|---|---|
| `reader` | [file_reader](file_reader/) 按授权清单和文件内容读取文本、Office 和 PDF |
| `schema`、`mapping`、`workflow` | [主稿与运行控制](../../src/backend/lca/control.py) 共用一个受控修订及身份 |
| `openlca` | [control_openlca](control_openlca/) 查询、核验和求解。建模入口由宿主核稿后执行 |
| `calculation` | [calculation](calculation/) 算式和同量纲换算，保留[计算回执](../../docs/zh-CN/architecture/ARTIFACTS.md#计算回执) |

[Schema Editor 手册](schema/docs/)和[Calculation 手册](calculation/docs/)经统一的 [workflow.help](../../docs/zh-CN/architecture/MCP_TOOLS.md#按需查手册) 按主题读取。`schema/` 只存手册，操作沿用宿主的控制服务。

[_adapter](_adapter/) 读取各包的 `.mcp.json` 与 `harness.yaml`。每个 MCP 包声明一个同名 stdio 服务。`shared/` 放共用实现。个人工具放 `.local/harness/tools/`，参看[开发示例](../../.agents/skills/harness-edit/references/tools.md)。`npm run doctor` 检查声明，实际服务另行联调。
