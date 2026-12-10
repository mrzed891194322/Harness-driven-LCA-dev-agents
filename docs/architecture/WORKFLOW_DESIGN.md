# 工作流的执行与交付（v6）

## 外层队列

控制面板把计划保存到 `workspace/artifacts/plan/`；full-lca 读 `main_plan.yaml`，revise-lca 同时使用原计划和 `revise_plan.yaml`。FastAPI 把启动请求交给进程内的 `workflow/service.py`。外层 `runner.py` 按工作流包 `workflow.yaml` 的 `nodes` 排队，进入节点前解析 `requires`。修订使用最新可读输入，新输出写入相应的 revision 路径，原版输入可供对照。

下游发现自己无法修正的上游问题时，由编排者 `deliver(exit="redo_upstream")`，给出目标节点（须在本节点 `redo.may_redo` 内）、产物、证据与所需修改。宿主按目标插入重做段；超出工作流级 `max_redos` 时终止本次回溯。节点内的派工、返工、检查重试分别受 `budget` 的 `max_dispatches`、`max_rework`、`max_check_retries` 约束，耗尽按 `on_exhausted` 结束节点；与跨节点回溯分别计数。

## 工作流包、节点与 agent

`harness/workflows/<id>/` 是自包含的包：`workflow.yaml` → `nodes/<node>/node.yaml` → `nodes/<node>/agents/<agent>.yaml`。`node.yaml` 用 `orchestrator: <id>` 和 `agents: [<id>, ...]` 引用 agent 文件；agent 的 kind、提示词、模型、工具、`allow`、`writes`、`access` 只写在各自文件里。加载与校验在 `backend/workflow/config.py`（`load_workflow`），包结构 lint 为 `src/scripts/dev/lint_workflow_packages.py`。

每个节点是星形（`node_graph.py`，LangGraph）：

| 角色 | 职责 |
| --- | --- |
| 编排者（kind `orchestrator`） | 统一提示词 `harness/specs/message/prompts/orchestrator.md`，不改业务文件。用 `send` 向子 agent 派工、转交文件授权，收集回报，最后 `deliver` 结束节点：`submit`（交付产物，触发宿主 checks）、`blocked`、`failed`、`redo_upstream`。 |
| 写者（kind `worker`，有 `writes`） | 只写 `writes` 列出的产物槽位文件和自己的 `runs/<wf>/<node>/<agent>/`；完成后 `send` 回编排者。 |
| 审核者（kind `reviewer`） | 只读审核，`send` 回编排者给出通过 / 返工意见及证据。 |

子 agent 只能 `send` 给编排者，子 agent 之间不直接通讯。详见 [编排者与子 agent](DELIVERY_PRIMARY_AGENT.md)。

## 交付与门禁

编排者 `deliver(submit)` 时，宿主对产物 spec（`harness/specs/<spec>/`）运行 checks 与 `outputs_digest`；不过就写 `messages/check_failures/round_N.md` 并把 `<check_failure>` 送回编排者，计入 `max_check_retries`。全部通过后节点完成。目录输出可包含多份文件；派生输出通过包中锁定脚本渲染（`spec_render`）。

## 同一轮的执行记录

`pi_driver.py` 构造 SessionLaunchSpec，含模型、工具（显式 id）、PathGuard 读写范围与 settle 策略。宿主经 Unix socket 使用协议 v2 连接单实例 pi-runtime。会话注入按 run、节点、revision、agent 和 attempt 归档到 `workspace/runs/_run/sessions/` 与 `workspace/audit/runs/<run_id>/sessions/`。面板通过 `GET /api/workflow/progress?after_seq=` 续读 `workspace/runs/_run/events.jsonl`；活动记录含 `message_sent`、`deliver`、`check_failed`。见 [会话注入记录](../ops/SESSION_INJECTION.md)。
