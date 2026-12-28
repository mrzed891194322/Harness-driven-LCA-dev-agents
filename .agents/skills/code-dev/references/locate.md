# 模块地图

| 入口 | 实现 |
|---|---|
| 计划、运行、成果、定义浏览 | `src/frontend/web/app/{plan,runs,results,harness}/` 和 `src/frontend/web/lib/workspace.ts` |
| 状态、设置、教程 | `src/backend/api/app.py`、`src/backend/services/` |
| 项目、资料、预览、启动、恢复、历史 | `src/backend/lca/api.py` 的 `/api/lca` 路由 |
| 声明和计划 | `definitions.py`、`planning.py`。以选定用途和定义生成本轮配置 |
| 资料读取 | `sources.py` 按内容提供预览，保留上传原件 |
| 执行 | `runner.py` 持久化节点顺序，`runtime.py` 在节点内部执行 LangGraph |
| 角色工具与模型 | `control.py`、`pi.py`、`src/backend/pi_client/` 和 `src/pi-runtime/src/` |
| 当前稿、检查点和历史 | `storage.py` 的 `Project`，正式 ZIP 由 `api.py` 生成 |

没有父路径的 Python 文件均在 `src/backend/lca/`。
