# 离线验证

在独立开发副本使用临时项目、合成原件和模拟回合。避免连接研究者的数据库、真实 Pi 会话或线上服务。仓库根目录配置完成后按改动选择命令。

```bash
uv run --no-sync python src/scripts/doctor.py
uv run --no-sync pytest -q src/tests/test_lca_*.py
uv run --no-sync pytest -q
npm run typecheck
npm run test:runtime
```

新增定义要检查加载、预览、角色提示和提交。修改存储时要覆盖旧读、两人共写、校验拒收、保存中断、重复请求、历史不可改和路径隔离。修改资料入口时至少验证单值、多文件、混合资料与不可读原件。修改界面后核对计划切换、暂停恢复和历史下载。

分别报告已运行检查、无法执行的检查及其影响。模拟回合的结果无法证明真实模型提取准确或 openLCA 查询可用。
