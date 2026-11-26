# 从安装到关闭

1. 在用户要运行的仓根核对 Git、Node.js ≥22、npm 与 uv；确认 openLCA 2.x 已打开目标数据库，并启用 IPC Server（默认 8080）。根 `config.toml` 的 `[gui]` 默认 `web_port=3000`、`api_port=8800`；`[openlca]` 配置 `ipc_port` 与 `database_name`。使用 control_openlca 的节点在创建会话前会校验目标库名。
2. `npm run status` 区分 ready、partial、stopped。首次安装运行 `npm start`，官方脚本执行 uv sync、npm install、构建 pi-runtime 并后台启动三服务；项目缓存位于 `.uv-cache/` 和 `.npm-cache/`。依赖与构建就绪时可用 `npm run dev`。ready 时沿用当前实例；partial 时先定位缺失服务与日志。
3. 用户要求更新时，先核对 Git 工作区、`npm run status`、`GET /api/workflow/status`。等运行结束再按授权更新（可快进时 `git pull --ff-only`）。回到配置文件默认值时清除前一环境的覆盖：
   ```bash
   unset OPENLCA_IPC_PORT {LCA_HARNESS,HARNESS}_WORK_SERVER PI_RUNTIME_MOCK PI_RUNTIME_PRIVATE GUI_API_PORT GUI_WEB_PORT PI_RUNTIME_SOCKET
   ```
   保留此次部署明确指定的覆盖。依赖清单变化用 `npm run restart` 同步、构建并启动；只改 Pi TS 时也要确认 `npm run build -w @harness/pi-runtime` 成功，启动器优先读取 dist/main.js。
4. 重启或启动后以 `npm run status`、`npm run doctor` 检查。只读查看 `/api/diagnostics/environment` 的 node、pi_agents、python_agent、harness_specs 健康标志、openlca.status 和 model.credential_set；不要输出凭据正文。
5. 关闭面板用 `npm run stop` 后再查 status。维持单实例，避免手写 uvicorn/next/Pi 命令或使用 `--foreground`。OpenLCA 保持独立；不要调用内部 cleanup_output 或清理用户数据。
