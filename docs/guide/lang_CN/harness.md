# 配置位置

| 相对目录 | 用途 |
|---|---|
| `workflows/<id>.yaml` | 目标节点、计划字段、按用户声明前置的转换 |
| `nodes/<id>/node.yaml` | 输出、入口、岗位、允许的联系人、唯一交卷人 |
| `schemas/<id>.json` | 数据类型和结构约束 |
| `tools/<id>/` | MCP 服务与允许的业务操作 |

内置根目录是 `harness/`，个人根目录是 `.local/harness/`。同类 ID 不得重名。资料与成果归档在 `.local/projects/<pid>/`。每次启动时宿主重建 `workspace/projects/<pid>/`，只装入本次所选内容。个人常用提示位于 `.local/prompts/`。

见 [个人工作流示例](../../../.agents/skills/harness-edit/references/workflow.md)、[节点执行](../../architecture/WORKFLOW_DESIGN.md) 和 [工具权限](../../architecture/MCP_TOOLS.md)。
