# 按失败轮次排查

先查面板和 `/api/workflow/status`，记录 run、节点、revision 和 attempt。按顺序读 `workspace/runs/_run/work-record.md`、同目录 events.jsonl、该轮 sessions/<leaf>/injection.md，再看 `.local/logs/{backend,pi-runtime,web}.log` 尾部，最后从 diagnostics/environment 提取各组件状态。摘录前脱敏。

| 现象 | 核实与处理 |
| --- | --- |
| Pi 握手或 MCP 服务未就绪 | 检查协议 v2、Unix socket 路径长度、服务 cwd、声明的命令与依赖。核对 MCP env 中含 `$`、`!` 的值是否被 shell 展开，避免打印值。协议不匹配时在授权窗口重建并重启面板。 |
| 建会话前被拦截 | 对照 `openlca.database_name` 和实际打开的库；`env_database_mismatch` 先核实目标库。requires 报缺时核实本轮 main_plan.yaml / revise_plan.yaml 和前序产物。模型预检 401 查凭据是否配置，429 查限额，503 查提供商可用性。 |
| 回合没有交卷或反复同参 | `no_submit` 查实际可见工具和最后一次拒收。第 3 次同参 `phase=soft_block` 要改变参数或做法，第 4 次 `phase=hard_abort` 会以 `same_tool_limit` 中止。 |
| 绑定、审核或完成失败 | `binding_drift` 对照本轮绑定；`gate_drift` 对照接受时和复检时产物；`terminal_guard_failed` / `stale` 查当前输出摘要、批准摘要与失败检查。修正后重审。 |
| 上游重做失败 | `redo_payload_missing` 查请求与批准先后，`redo_limit` 查本次回溯预算。 |
| 中间结果越界 | `result_targets_produces`、`result_outside_area` 核实 results 专属目录、run、角色与授权目标。 |
| 报告派生不一致 | `render_mismatch`、`render_stale` 对照权威 JSON、渲染输入和 revision，按绑定重新执行 spec_render。 |
| OpenLCA IPC | ok 表示可用；busy 查互斥占用或 .uncertain 记录；down 查 IPC 是否启用及端口。保留锁与现场，不做探测性导入或计算。 |
