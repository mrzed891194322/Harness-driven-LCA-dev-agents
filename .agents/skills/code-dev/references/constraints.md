# 离线验证

保持宿主复验、路径隔离、revision、审核摘要和接受信封检查。对运行记录用临时 workspace。测试设置 `OPENLCA_IPC_PORT=1`，`src/tests/conftest.py` 有端口和 Unix socket 拦截。不要借用现网服务、数据库或历史运行。

在仓根运行三个独立检查：`uv run python src/scripts/dev/lint_spec_checks.py`、`uv run python src/scripts/dev/lint_spec_completeness.py`、`uv run python src/scripts/dev/lint_spec_neutrality.py`。改注入时运行 `uv run pytest src/tests/t_repo/test_snapshot_stable.py`，修改接口或图时加跑对应工作流测试及全量 pytest。前端和 runtime 运行 `npm run typecheck`、`npm run test:runtime`，再用 `npm run doctor` 检查装配。保留 `test_plan_isolation.py` 与 `test_service.py` 的既有文件扩展名失败断言，记录真实结果。
