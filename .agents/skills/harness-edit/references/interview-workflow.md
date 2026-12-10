# 工作流包问题清单（harness-arch-v6 §10.7.4）

按轮推进；逐节点问题（W4–W11）按节点顺序逐个走完再进入下一个节点，同一轮内可合并同一节点的相邻问题。

| 轮 | # | 问题 | 必填 | 默认 | 可跳过条件 |
|---|---|---|---|---|---|
| 1 | W0 | 新建、复制已有包再改，还是修改已有包？ | 是 | — | 指令已说明 |
| 1 | W1 | 工作流目标（一句话）与 id、title | 目标与 id 必填 | title 默认同 id | 修改流程中 id 不变则跳过 |
| 1 | W2 | 工作流级设置：`plan_file`、`start_rev`、`max_redos` | 否 | `plan_file: main_plan.yaml`；`start_rev: zero`（修订类选 `next`）；`max_redos` 无默认，须用户给（参照 `full-lca` 为 2） | 用户说「用默认」时用默认；`max_redos` 仍要确认 |
| 2 | W3 | 节点列表与执行顺序（节点短名） | 是 | 无默认 | 复制 / 修改流程中沿用原节点列表时跳过 |
| 3 | W4 | 每个节点交付哪份产物 spec？只从现有 `kind: product` 中选（如 `lca-bom`、`lca-mapping`、`lca-report`） | 每节点必填 | 无默认；不提供「新建 spec」选项 | — |
| 3 | W5 | 每个节点的槽位路径（`produces.slots`）、`requires`、`inject` 规则 | 槽位必填 | 槽位默认取所选 spec 的输出名并沿用同类节点现有路径（须确认）；`requires` / `inject` 默认空 | 复制流程沿用原值 |
| 3 | W6 | 每个节点可回溯到哪些上游节点（`redo.may_redo`） | 否 | 默认空（不可回溯） | 单节点工作流跳过 |
| 4 | W7 | 编排者 id 与子 agent：编排者 id；子 agent 几个、各自 id 与 kind（`worker` / `reviewer`），是否要 reviewer | 是；编排者恰好 1 个，子 agent ≥1；kind 必填 | 编排者 id 默认 `orchestrator`；子 agent 无默认；不默认加 reviewer | — |
| 4 | W8 | 每个子 agent 的职责与提示词要点（写进 `agents/<id>.yaml: prompt`） | 否 | 默认省略，只用宿主默认提示词（`message/prompts/subagent.md`，reviewer 再加 `reviewer.md`） | 用户不写时跳过 |
| 5 | W9 | 每个**子 agent** 用哪些工具包？是否用 `allow` 限定具体工具 | 否 | 默认不挂；编排者不问（系统工具固定为 `harness_control` 的 `send` / `deliver` / `node_status` + 文件只读） | 用户不关心时跳过；工具包 id 只能从现有包中选 |
| 5 | W10 | 写路径：各 worker 可写哪些本节点槽位（`agents/<id>.yaml: writes`） | 写产物的 worker 必填 | 未声明即只读；每个必需槽位至少被一个 worker 覆盖 | reviewer、编排者不问（只读） |
| 5 | W11 | 节点预算：`max_dispatches`、`max_rework`、`max_check_retries`、`on_exhausted` | 否 | 参照 `full-lca` lca-mapping：10 / 3 / 3 / `failed`（须确认） | 用户说「用默认」时跳过 |
| 6 | W12 | 汇总确认：包内文件树 + 每文件关键字段 + 默认值标注 | 是 | — | 不可跳过 |

写入位置：
- W7 的编排者 id 写进 `node.yaml: orchestrator`，子 agent id 写进 `node.yaml: agents`；两处引用合计与 `agents/*.yaml` 一一对应，agent id = 文件名。
- 所有 agent 的 `prompt` / `tools` / `allow` / `writes` / `max_turns` 等只写进各自 `agents/<id>.yaml`；`node.yaml` 与 `workflow.yaml` 不出现这些键。
- **本清单没有编排者提示词问题**：编排者文件保持模板原样（`kind: orchestrator`，不写 `prompt`），编排行为由共用的 `harness/specs/message/prompts/orchestrator.md` 给出。
- agent id 不得用保留名：`messages`、`results`、`_run`、`status`、`attempt_*`、`host`，以及 `done`、`failed`、`blocked`、`redo_upstream`；子 agent id 不得与编排者 id 相同。

## 报错 → 问题编号

| 报错片段（lint_workflow_packages / 加载器） | 回到 |
|---|---|
| `workflow.yaml` 的 id / title / plan_file / start_rev / max_redos | W1、W2 |
| `nodes 引用的节点目录不存在` / `节点目录未被 workflow.yaml 引用` | W3 |
| `produces.spec` / `invalid spec id` / 槽位名不在 spec outputs | W4、W5 |
| `槽位路径` / `requires` / `inject` | W5 |
| `may_redo` | W6 |
| `orchestrator` / `agents` 缺失、`引用的 agent 文件不存在`、`未被 node.yaml 引用`、`kind: orchestrator`、`保留名` | W7 |
| `prompt` 键出现在 node.yaml / workflow.yaml | W8（改写进 agent 文件） |
| `tools` / `allow` / `系统工具 server` / `系统动作` | W9 |
| `writes` / `不在本节点 produces.slots` / `没有被任何 worker 的 writes 覆盖` / `reviewer 不得声明 writes` | W10 |
| `budget` | W11 |
| `只允许 workflow.yaml 和 nodes/` / `节点目录只允许 node.yaml 和 agents/` | 生成步骤出错（不回问，修暂存目录结构） |
