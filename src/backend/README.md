# 后端

[api/app.py](api/app.py) 挂载 [项目 API](lca/api.py)，保留设置、模型、诊断与教程。项目请求位于 `/api/lca`。

| 模块 | 负责内容 |
|---|---|
| lca/definitions.py、planning.py | 校验注册表，装配计划、资料、提示与权限 |
| lca/runner.py | 串行执行已确认的节点列表、暂停和恢复 |
| lca/runtime.py、pi.py | LangGraph 内部路由，按角色创建 Pi 会话 |
| lca/control.py、sources.py、storage.py | 受控操作、证据读取、唯一主稿与交卷 |
| core、pi_client、services | 运行契约、Pi 连接、模型设置与诊断 |

使用[开发说明](../../docs/README.md)和[测试说明](../tests/README.md)。
