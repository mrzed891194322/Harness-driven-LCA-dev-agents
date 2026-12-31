# 配置一个节点

内置定义在 `harness/`，个人定义在 `.local/harness/`。个人节点使用独立 ID。每个节点直接出现在计划页，不需要再注册一个跨节点流程。

| 文件 | 内容 |
|---|---|
| `harness/public/common.md` | 全员通用的证据、异常处理与协作说明 |
| `nodes/<id>/node.yaml` | 任务、计划字段、输入、输出类型、入口、成员列表与可选回合预算 |
| `nodes/<id>/common.md` | 该节点成员共享的业务提示，可省略 |
| `nodes/<id>/agents/<name>.yaml` | 该成员的 `task`、`tools`，以及可选的 `contacts` 和 `model` |
| `schemas/<id>.json` | 输出数据类型与结构约束 |
| `tools/<id>/` | MCP 服务、可用操作及工具自己的访问边界 |

## 只改配置就能更换分工

单人完成时，在 `node.yaml` 中将 `entry` 设为成员 ID，`agents` 只列此人。把完成任务需要的工具和 `deliver` 挂给该成员，省略联系人。以下例子只展示单人前景清单的成员配置，节点可沿用内置前景清单的计划字段和公共提示。

```yaml
task: 从台账建立前景清单，注明依据、换算和未解决的缺口。
tools:
  reader: [read]
  schema: [read, inspect, edit, validate]
  workflow: [help, pause, deliver]
  calculation: [evaluate]
```

用 `reader.read(source="S1")` 读原件，用 `schema.read()` 读主稿。需要 PDF 时改为 `reader: [read, pdf]`。计算只开放 `evaluate`。这个岗位可用 `workflow.help(tool="calculation")` 看目录，加 `topic="variables"` 读变量示例。去掉 `help` 后仍可计算。详见[按需查手册](../../architecture/MCP_TOOLS.md#按需查手册)。

多人时在成员列表中追加名字，各写一份配置。给需要交接的成员挂 `send`，在 `contacts` 中列出可联系的人。成员顺序不规定实际动作。入口能到达各成员，每个人有路径回到唯一挂载 `deliver` 的成员即可。如果某人只应复核主稿，可挂 `schema: [read, inspect, validate]` 和 `workflow: [help, review, send, pause]`，不挂 `edit`。

个人常用提示保存在 `.local/prompts/`。资料与成果归档在 `.local/projects/<pid>/`，每次启动时宿主重建 `workspace/projects/<pid>/` 并装入本次所选内容。旧计划和历史记录仍可读取。

见[个人双人示例](../../../.agents/skills/harness-edit/references/workflow.md)、[节点执行](../../architecture/WORKFLOW_DESIGN.md)和[工具权限](../../architecture/MCP_TOOLS.md)。
