# 交卷角色与门禁

所有 agent 都要通过 `spec:` 绑定规格并显式调用 `{{submit_tool}}`（现网 `mcp__harness_work__submit`）。本轮工具公布的路由枚举来自规格出口与节点出边的交集。

| 三件套角色 | 绑定与责任 |
| --- | --- |
| orchestrator | `harness/specs/orchestrate`。读产物、派工、汇总，用 `assign_executor`、`assign_reviewer` 交接任务，用 `done`、`blocked` 或 `redo_upstream` 提交决定。要求重做时进入审核。 |
| executor | 写节点产物时绑定 `{from: produces}`，无需写节点产物的执行型助手可绑 `exec-handoff`。以 `done` 或 `blocked` 交回编排者。 |
| reviewer | `harness/specs/review-verdict`。只读审核，按证据交 `approve`、`reject`、`approve_redo_upstream` 或 `terminate`。 |

复杂编排默认推荐三件套；薄档可单 executor。full-lca 与 revise-lca 的现有双角色节点由 executor 写产物、reviewer 审核，批准后直接经过完成守卫。实际转移见 `harness/workflows/flows/default-{thin,pair,trio}.yaml`。

## 产物、依据与完成

节点 `requires` 声明必需文件；`produces` 给出规格、槽位和路径。规则说明如何引用依据、何时信息不足需要阻塞。规格控制可用出口、必填字段、输出 schema 和 checks。工具接受后，宿主核对同一接受信封并复检门禁；有审核目标时，批准摘要必须对应当前文件。

报告节点有五个槽位：权威 `report/lca_report.json`、由 `spec_render(slot="report_md")` 派生的 `report/lca_report.md`、`report/calculation-plan.json`、`report/results.json`、`report/raw`。修订时读取结构化前序与原报告，向 revision 对应路径交付，保持原报告可追溯。结果型助手在专属结果区写中间结果，由宿主交给目标消费者。
