# 后端

[api/app.py](api/app.py) 挂载 [项目 API](lca/api.py)，保留设置、模型、诊断与教程。项目请求位于 `/api/lca`。

| 模块 | 负责内容 |
|---|---|
| lca/definitions.py、planning.py | 校验注册表，装配计划、资料、提示与权限 |
| lca/runner.py | 取得项目锁，执行确认的节点，按回存数据启动新一轮 |
| lca/workspace.py | 重建当前项目的工作区，装入选定资料，按本轮归属回存成果与回执 |
| lca/journal.py | 按运行编号追加长期事件，遮蔽常见凭据 |
| lca/runtime.py、pi.py | LangGraph 内部路由，按角色创建 Pi 会话 |
| lca/control.py、sources.py、storage.py | 受控操作、证据读取、唯一主稿与交卷 |
| core、pi_client、services | 运行契约、Pi 连接、模型设置与诊断 |

运行文件在 `workspace/projects/<pid>/`。长期日志在 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。详见[工作区与归档](../../docs/zh-CN/architecture/ARTIFACTS.md)。

使用[开发说明](../../docs/README.md)和[测试说明](../tests/README.md)。
