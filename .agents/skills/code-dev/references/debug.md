# 追查某一轮

1. 从 `workspace/runs/_run/work-record.md` 找节点和轮次，在 `events.jsonl` 对齐 `injection`、`session_ready`（含 `agent_kind`）、`message_sent`、`deliver`、`check_failed`、`submit_rejected`、`host_checks`。摘要漂移看 `gate_drift`，派生输出看 `render`，同参熔断看 `phase`。
2. 打开 `workspace/audit/runs/<run_id>/sessions/<node[@revN]>.<agent>.<attempt>/injection.md` 或同目录 JSON，核对规则、工具与技能、任务上下文三段。仓侧 `.local/runs/<run_id>/sessions/<leaf>/` 下的 injection、transcript.jsonl 及可用的 first_request.json 可与实际调用对照。按 [会话注入说明](../../../../docs/ops/SESSION_INJECTION.md) 区分宿主记录与首次请求。只摘与故障相关的脱敏字段。
3. 核对 `harness_control` 当轮工具（按 kind 过滤：编排者 `send`/`deliver`/`node_status`，写者 `send` + `spec_*`，审核者 `send`）；用 PathGuard 的实际授权区分读取、浏览和写入。用 `npm run doctor` 免模型检查整套编排加载和系统提示渲染。
