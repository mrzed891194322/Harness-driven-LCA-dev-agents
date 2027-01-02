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

`test_lca_sources.py` 覆盖非 PDF 资料读取，`test_file_reader.py` 验证 PDF 全页、区域放大与定位，`test_calculation.py` 验证简写参数、精确值复用和回执隔离，`test_lca_contract.py` 核对交付基准、原始读数、建议修正、采用值、跨行引用、汇总和分项互斥及旧稿修订，`test_lca_storage.py` 验证共享工作稿、修订、回执与写入事务恢复，`test_lca_runtime.py` 覆盖权限、图与 Pi 离线联调，`test_lca_workflow.py` 验证项目 API、原件直读、标准复用、重新运行、回执校验、修订继承及版本导出。`test_revision.py` 验证前景清单从父版修订时装载父版、生成条目意见、拒绝静默新建，以及普通新建不装入已保存父版。`test_project_name.py` 验证项目显示名称的保存、目录列举和非法名称拒绝。`test_lca_mapping.py` 保留 mapping@2 历史回归。`test_mapping_adoption.py` 检查新版计入规则、错配回执、独立用量与冲突行。`test_provider_evidence.py` 通过模拟 IPC 客户端检查实际 MCP 返回与本轮回执。`test_cell_evidence.py` 核对可明确定位的单元格。测试禁止连接实际 openLCA 和用户运行时。真实数据库映射正确性另做研究验证。

## 本机模型实测

见[外部测试包说明](cases/foreground/README.md)。仓库提供通用脚本与合成用例，论文及真实案例单独保存。下载的 ZIP 或解压目录请放在仓库外。使用 `--run --collect` 生成单次回传包。正式运行后记下项目 ID 与运行编号，从 `.local/projects/<pid>/runs/<run_id>/logs.jsonl` 查工具结果、交接和交付。

## 新版映射回归和本机统计

测试包含纯文本定位及单格原值、候选回执、原始量与折算、服务交付、缺证及跨行覆盖、非映射 Schema 字段调整和跨角色写入。替换原始观察必须由作者显式选择。即使采用快捷写入，交卷仍检查完整结构和回执。

在运行结束后，从仓库根目录指定项目和运行编号。用一个尚不存在的 CSV 文件名，保留原始日志在本机。

```bash
python3 src/scripts/mapping_run_stats.py --project PROJECT_ID --run-id RUN_ID --csv run-counts.csv
```

跨版本比较应固定计划、模型和库身份，按首次尝试记录，重跑单列。历史映射失败率取 `map_record`、`map_candidates`、`map_select`、`map_defer`、`map_summary` 五项失败数之和除以其调用数之和。每次重试单独计数，批量调用计一次。`map_item`、查库和计算另计。分母为零时记“未调用”。

例如，三次补候选分别被权限拦截、返回错误、成功，计三次调用和两次失败。随后成功登记一条 `disputed` 意见，计一次复核成功和一次有异议，映射失败率仍为 2/3。若另一次映射调用缺少结果，则保留两次已知失败和一次结果未知，整体失败率记 `unknown`。详见[统计口径](../../docs/zh-CN/architecture/MCP_TOOLS.md#映射运行统计)。

## 工具、权限与恢复验证

`test_mapping_compact.py` 验证不同角色名下的授权、窄权限写入、候选和自动折算。`test_mapping_basis.py` 验证批量基准、计算来源和归档。`test_mapping_loopback.py` 与 `test_budget_handoff.py` 使用本地脚本模型，执行实际 Pi、LangGraph 与 MCP 交接，包括无底层补丁交付、权限提示、角色耗尽及保留工作稿。预置回执仅用于验证机制。运行统计分别导出各映射动作、已明确拒权的工具返回、自动折算、提醒与预算回交；SDK 在工具执行前拒绝的调用还应核查事件。
