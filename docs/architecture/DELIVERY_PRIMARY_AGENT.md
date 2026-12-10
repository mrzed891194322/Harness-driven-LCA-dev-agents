# 编排者与子 agent（v6）

每个节点 = 1 个编排者 + ≥1 个子 agent，星形通讯，系统工具由 `harness_control` 提供，按 kind 过滤、不可配置（`backend/workflow/access.py: system_tools`，见 [MCP 工具](MCP_TOOLS.md)）。

| kind | 可见系统工具 | 权限 |
| --- | --- | --- |
| `orchestrator` | `send`、`deliver`、`node_status` | 读计划、输入、产物、自己的 agent 目录与经消息授权的文件；不写任何文件。提示词统一，节点内不写 prompt。 |
| `worker` | `send`；有 `writes` 时另有 `spec_inspect`、`spec_validate`，槽位声明了骨架 / 派生时再加 `spec_scaffold` / `spec_render` | 写 `writes` 列出的产物槽位文件（按文件授权）+ 自己的 agent 目录。 |
| `reviewer` | `send` | 只读（同编排者），不写任何文件。 |

- `send(to, intent, body, files)`：子 agent 的 `to` 只能是编排者；`files` 给接收方授予这些文件的读权限（默认拒绝）。消息落在 `runs/<wf>/<node>/messages/`，由宿主管理。
- `deliver(exit, ...)`：仅编排者可用，`exit ∈ {submit, blocked, failed, redo_upstream}`；`redo_upstream` 需给出 `may_redo` 内的目标节点与理由。交付存档在 `runs/<wf>/<node>/<orchestrator>/attempt_N/submit.json`。
- 用户工具包按 agent 文件的 `tools: [<id>]` + `allow: [<工具名>]` 显式暴露，不支持通配；审核者通常只给只读工具。

## 产物、依据与完成

节点 `requires` 声明必需文件；`produces` 给出产物 spec 与槽位路径。规则说明如何引用依据、何时信息不足需要阻塞。产物 spec 控制输出 schema 与 checks；宿主在 `deliver(submit)` 时复检，失败以 `<check_failure>` 送回编排者。

报告节点有五个槽位：权威 `report/lca_report.json`、由 `spec_render(slot="report_md")` 派生的 `report/lca_report.md`、`report/calculation-plan.json`、`report/results.json`、`report/raw`。修订时读取结构化前序与原报告，向 revision 对应路径交付，保持原报告可追溯。原 `results` 交付形态（结果区）已删除。
