# 离线验证

在仓库根同步依赖并构建 Pi。请使用临时测试项目和本地模拟模型。

```bash
uv sync
npm install
npm run build -w @harness/pi-runtime
npm run doctor
uv run --no-sync pytest -q
npm run test:runtime
npm test -w @harness/web
node --test src/scripts/*.test.mjs
npm run typecheck
npm run build
```

`test_lca_sources.py` 覆盖资料读取，`test_lca_storage.py` 验证共享工作稿、修订、回执与中断恢复，`test_lca_runtime.py` 覆盖权限、图与 Pi 离线联调，`test_lca_workflow.py` 验证项目 API、资料用途、交接、续跑和版本导出。测试禁止连接实际 openLCA 和用户运行时。真实数据库映射正确性另做研究验证。
