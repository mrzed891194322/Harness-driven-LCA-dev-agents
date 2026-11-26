# 工作流的执行与交卷

## 外层队列

控制面板把计划保存到 `workspace/artifacts/plan/`；全量编排读 `main_plan.yaml`，修订编排同时使用原计划和 `revise_plan.yaml`。FastAPI 把启动请求交给进程内的 `workflow/service.py`。外层 `runner.py` 按 orchestration 的 `nodes` 排队，进入节点前解析 `requires`。修订使用最新可读输入，新输出写入相应的 revision 路径，原版输入可供对照。

当下游发现自己无法修正的上游问题时，回执须给出目标节点、产物、字段、证据与所需修改。宿主保留待批载荷，审核批准后才按上游目标插入重做队列。无效目标或超出 `max_redos` 会终止本次回溯。节点内的返工受 flow 回边的 `max` 和耗尽出口约束，与跨节点回溯分别计数。

## 节点、角色与路由

`harness/workflows/orchestrations/` 选节点，`nodes/` 声明输入、产物、角色和出边，`agents/` 提供角色模板。每个角色显式绑定 `spec:`；写者可用 `{from: produces}`。加载器将绑定规格的出口与该角色的 `flow.edges` 求交，生成本轮交卷 schema。每个角色都用 `{{submit_tool}}`（现网 `mcp__harness_work__submit`）交卷。`node_graph.py` 按已接受回执的出口推进 LangGraph。

| 默认流 | 派工与返回 |
| --- | --- |
| `default-thin.yaml` | 单 executor 写产物并交卷。适用于无需独立审查的简单节点。 |
| `default-pair.yaml` | executor 的 `done` 转 reviewer；`approve` 进入完成守卫，`reject` 送回 executor。正式 full-lca 和 revise-lca 的 BOM、mapping、report 均采用此双角色结构。 |
| `default-trio.yaml` | 新建或重构复杂编排节点默认推荐三件套。orchestrator 不改业务文件，用 `assign_*` 派工；executor 写产物，以 `done` 或 `blocked` 交回；reviewer 审核后交回裁决。orchestrator 负责最终完成、阻塞或提出上游重做，重做须经 reviewer 批准。 |

模板在 `harness/workflows/flows/`。各角色的绑定和提交字段见 [交卷角色与门禁](DELIVERY_PRIMARY_AGENT.md)。

## 回执与门禁

MCP 按绑定校验提交并归档接受信封。宿主复检信封、包级 checks 与目标路径。进入 `done` 时，对效果投影后的状态检查节点全部输出；有审查目标时，当前输出摘要必须与批准摘要相符。审后更改产物需要重新审核。目录输出可包含多份文件；派生输出通过包中锁定脚本渲染。

节点内按目标和消费状态注入 `host_blocks`。执行者可看到 `<task>`、`<rework>`、`<check_failure>`，编排者可看到 `<handoff>`、`<review_result>`，授权消费者接收 `<result>`，重审用 `<re_review>`。中间结果独立于节点正式交付和面板下载。

## 同一轮的执行记录

`pi_driver.py` 构造 SessionLaunchSpec，含模型、工具绑定、权限与 settle 策略。宿主经 Unix socket 使用协议 v2 连接单实例 pi-runtime。会话的实际注入按 run、节点、revision、agent 和 attempt 归档。面板通过 `GET /api/workflow/progress?after_seq=` 续读 `workspace/runs/_run/events.jsonl`。先用 `work-record.md` 定位失败轮次，再对照注入、交卷与宿主核验事件。见 [会话注入记录](../ops/SESSION_INJECTION.md)。
