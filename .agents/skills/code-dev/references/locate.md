# 模块地图

| 入口 | 实现 |
|---|---|
| 计划、运行、成果、定义浏览 | `src/frontend/web/app/{plan,runs,results,harness}/` 和 `src/frontend/web/lib/workspace.ts` |
| 状态、设置、教程 | `src/backend/api/app.py`、`src/backend/services/` |
| 项目、资料、预览、启动、重新运行、历史 | `src/backend/lca/api.py` 的 `/api/lca` 路由 |
| 声明和计划 | `definitions.py`、`planning.py`。以选定用途和定义生成本轮配置 |
| 资料读取 | `sources.py` 处理非 PDF，`harness/tools/file_reader/` 读取 PDF 与局部图，`pages.py` 限制 MCP 文本字节数 |
| 计算回执 | `harness/tools/calculation/` 执行计算及换算，`calculations.py` 核对前景清单采用的结果及其上游回执 |
| 执行 | `runner.py` 管理一次启动、节点顺序与归档，`runtime.py` 在节点内部执行 LangGraph |
| 工作区和归档 | `workspace.py` 的 `stage`、`publish` 负责本轮装入与回存，`journal.py` 的 `Journal` 追加长期日志 |
| 角色工具与模型 | `control.py`、`pi.py`、`src/backend/pi_client/` 和 `src/pi-runtime/src/` |
| 当前稿、检查点和历史 | `storage.py` 的 `Project`，正式 ZIP 由 `api.py` 生成 |

没有父路径的 Python 文件均在 `src/backend/lca/`。从[工作区与归档](../../../../docs/zh-CN/architecture/ARTIFACTS.md)核对两处根目录，按[会话调试](debug.md)查指定轮次。
