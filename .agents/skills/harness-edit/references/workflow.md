# 工作流包（harness-arch-v6 §4、§5、§9）

一个工作流一个目录，三级结构，包内只允许这些文件：

```
harness/workflows/<id>/
  workflow.yaml                    # 工作流级：id, format, title, plan_file, start_rev, max_redos, nodes
  nodes/<node>/node.yaml           # 节点级：id, title, requires, produces{spec, slots}, inject, redo, budget,
                                   #         orchestrator: <id>, agents: [<id>...]
  nodes/<node>/agents/<agent>.yaml # agent 级：一个 agent 一个文件
```

范例：`harness/workflows/full-lca/workflow.yaml`、`full-lca/nodes/lca-mapping/node.yaml`、`full-lca/nodes/lca-mapping/agents/{orchestrator,mapper,reviewer}.yaml`。

## 引用规则（D17、D18）

- `workflow.yaml: nodes` 与 `nodes/*/` 目录一一对应；节点 id = 目录名。
- `node.yaml` 必须有 `orchestrator: <id>`（恰好 1 个，文件 `kind: orchestrator`）和 `agents: [<id>...]`（≥1 个子 agent，`kind: worker | reviewer`）。两处引用合计与 `agents/*.yaml` 一一对应；目录里有文件但没被引用、或引用了不存在的文件都报错。agent id = 文件名。
- 上层不出现下层内容键：`workflow.yaml` 不写节点字段；`node.yaml` 不写 `prompt` / `tools` / `allow` / `writes` / `access`；权限只在 agent 文件。
- agent id 保留名：`messages`、`results`、`_run`、`status`、`attempt_*`、`host`、`done`、`failed`、`blocked`、`redo_upstream`。
- 只能引用已有工具包 id（`harness/tools/<id>/`）、已有产物 spec id（`harness/specs/<id>/`，`kind: product`）和 `harness/rules/` 下的规则。

## agent 文件

| 键 | 编排者 | worker | reviewer |
|---|---|---|---|
| `kind` | `orchestrator` | `worker` | `reviewer` |
| `prompt` | 可写（harness-edit 生成时不写） | 可选 | 可选 |
| `tools` / `allow` | 不允许 | 工具包 id / 按 server 限定工具 | 同 worker（只读工具） |
| `writes` | 不允许 | 本节点 `produces.slots` 槽位名 | 不允许 |
| `model` / `max_turns` / `max_nudges` / `timeout_min` | 可选 | 可选 | 可选 |

- 系统提示词顺序：全局规则 → 通讯 spec 的角色提示词（`message/prompts/orchestrator.md`；子 agent 用 `subagent.md`，reviewer 再加 `reviewer.md`）→ `<spec id=…>`（产物 spec 提示词）→ 节点 `inject` 规则 → agent 文件 `prompt` → 工具清单。
- 每个必需槽位至少被一个 worker 的 `writes` 覆盖。宿主按 agent 把权限编译进 launch spec 与 PathGuard：写权只到自己的槽位（文件槽位按文件、目录槽位到 `dir/**`）和自己的 `runs/<wf>/<node>/<agent>/`；他人文件只能经消息 `files` 授读；`messages/` 拒读。

## 通讯与出口

- 星形：编排者 `send` 给某个子 agent（intent `dispatch`）；子 agent 只能 `send` 给编排者（`report` / `review` / `blocked`）。reviewer 的 `review` 必带 `verdict {decision: rework | allow_submit, target, issues}`。
- 编排者 `deliver` 四个出口：`submit`（过产物校验，未过则带 `<check_failure>` 退回编排者）、`blocked`、`failed`、`redo_upstream`（`target_node` 须在 `redo.may_redo`，计入 `max_redos`）。
- 编排者可调 `node_status`（只读：预算余量、最近审核结论、消息记录）。
- 预算 `budget`：`max_dispatches`（编排者 send 次数）、`max_rework`（reviewer rework 次数）、`max_check_retries`、`on_exhausted: failed | blocked`。

## 校验

`uv run --no-sync python src/scripts/dev/lint_workflow_packages.py [--root <项目根或暂存包目录>]`，再跑 `npm run doctor`。
