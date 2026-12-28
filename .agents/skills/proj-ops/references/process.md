# 本地服务

1. 在仓库根核对 Git 状态、Node.js 22+、npm 和 uv。使用 `npm run status` 查看现有进程。已就绪时沿用当前实例。
2. 首次使用 `npm start`。之后可用 `npm run dev` 复用依赖和构建。检查 `npm run doctor`、`npm run status` 与面板设置。默认 Web 端口 3000，API 端口 8800。地址以 `config.toml` 和启动日志为准。
3. 需要查库时才核对 openLCA IPC、库名及版本。凭据由设置页管理。
4. 更新或重启前，通过 `GET /api/lca/catalog` 与 `GET /api/lca/projects/{pid}/run` 检查活动任务。暂停并保护项目资料，按授权范围更新，随后 `npm run restart`。仅关闭面板使用 `npm run stop`，保留用户项目和独立数据库。
