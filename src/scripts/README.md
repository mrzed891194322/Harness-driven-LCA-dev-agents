# 本地服务

在仓库根执行 `npm start`，同步依赖、构建 Pi 并启动 API、Pi 和 Web。已有依赖与构建时可执行 `npm run dev`。`npm run status` 检查进程，`npm run stop` 关闭，`npm run restart` 重启。进程记录和服务日志在 `.local/run` 与 `.local/logs`。实验记录按运行编号写入 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。

`npm run doctor` 静态装配内置与个人配置。`check_status.py` 辅助环境检查，`export_contracts.py --check` 校对 Pi 启动契约。

`foreground_case.py` 是[外部测试包入口](../tests/cases/foreground/README.md)。请从仓库外读取测试包。默认只做本地检查，显式 `--run` 会调用本机设置的模型。

[项目入口](../../README.md) · [服务管理](../../docs/zh-CN/ops/serve.md) · [测试](../tests/README.md)
