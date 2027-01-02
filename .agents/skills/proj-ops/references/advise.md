# 运行故障

先检查 `npm run status`、`npm run doctor` 和 `.local/logs/`，区分服务故障、配置错误、模型连接和数据库故障。

用 `GET /api/lca/projects/{pid}` 确认最近任务和历史版本。查具体操作时，按编号读取 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。窗口中仅有最近一次的最后 300 条预览。涉及原始输入、凭据或诊断内容时先检查敏感信息。

遇到等待补料、暂停或异常，先确认回存状态和正式回执。用户选择「继续本次运行」会启动新一轮并重建该项目的工作区。不要清空整个工作区、删除长期档案或替用户伪造回执。

[常见问题](../../../../docs/zh-CN/ops/troubleshoot.md) · [按运行编号排查](../../code-dev/references/debug.md)
