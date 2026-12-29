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
  harness_control:
    - read: [draft, source]
    - inspect_schema
    - edit
    - validate
    - pause
    - deliver
  calculation: [evaluate]
```

这里挂了两个服务。`harness_control` 提供读稿、查结构、写稿等操作，`calculation` 仅开放 `evaluate`。`read` 只在模型工具列表出现一次，`draft` 对应 `read()`，`source` 对应 `read(source="S1")`。`inspect_schema` 另行调用。需要 PDF 时在 `tools` 下追加 `file_reader: [pdf_read, pdf_search, pdf_render]`。

多人时在成员列表中追加名字，各写一份配置。给需要交接的成员挂 `send`，在 `contacts` 中列出可联系的人。成员顺序不规定实际动作。入口能到达各成员，每个人有路径回到唯一挂载 `deliver` 的成员即可。如果某人只应复核主稿，挂 `read: [draft]`、`review` 和需要的协作操作，不挂 `edit`。

个人常用提示保存在 `.local/prompts/`。资料与成果归档在 `.local/projects/<pid>/`，每次启动时宿主重建 `workspace/projects/<pid>/` 并装入本次所选内容。旧计划和历史记录仍可读取。

见[个人双人示例](../../../.agents/skills/harness-edit/references/workflow.md)、[节点执行](../../architecture/WORKFLOW_DESIGN.md)和[工具权限](../../architecture/MCP_TOOLS.md)。
