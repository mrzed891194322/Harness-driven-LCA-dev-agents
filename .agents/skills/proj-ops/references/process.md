# 本地服务

1. 在仓库根核对 Git 状态、Node.js 22+、npm 和 uv。使用 `npm run status` 查看现有进程。已就绪时沿用当前实例。
2. 首次使用 `npm start`。之后可用 `npm run dev` 复用依赖和构建。检查 `npm run doctor`、`npm run status` 与面板设置。默认 Web 端口 3000，API 端口 8800。地址以 `config.toml` 和启动日志为准。
3. 需要查库时才核对 openLCA IPC、库名及版本。凭据由设置页管理。
4. 更新或重启前，通过 `GET /api/lca/catalog` 与 `GET /api/lca/projects/{pid}/run` 检查活动任务。先等待运行结束并核对回存，避免丢失正在处理的数据。按授权范围更新，随后 `npm run restart`。仅关闭面板使用 `npm run stop`，保留用户项目和独立数据库。不要用删除工作区、个人配置或项目日志的方式替代停止服务。
