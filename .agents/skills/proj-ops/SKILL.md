---
name: proj-ops
description: 按用户指令安装环境、更新、启动、重启或关闭项目面板，并定位运行、Pi 会话和 openLCA IPC 故障。
---

# 项目运维

首次安装、更新与启停走 [面板进程](references/process.md)。从仓根 `npm run status` 开始。首次用 `npm start` 初始化，依赖与构建已就绪时用 `npm run dev`。更新或重启前检查正在运行的工作流，结束后用 status 与 doctor 验证。只关闭项目面板时用 `npm run stop`。

运行中出现阻塞、导入或计算失败时走 [运行故障](references/advise.md)，先查状态与对应轮次。启动器日志在 `.local/logs/`，研究操作的长期档案在 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。仅在用户授权的维护窗口处理进程。
