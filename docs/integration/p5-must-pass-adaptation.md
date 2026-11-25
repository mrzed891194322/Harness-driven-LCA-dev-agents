# P5 必过测试相对 P4-FIX 的合法适配登记

对照提交：P4-FIX `5f9616f21396258f503ffbad38e4f2532c6eaa59`；已随 P5 `29baba3f5e28faf8eafb98c2e5cc80d0ed45c841` 入库。断言语义未改；下列为显式 submit / 路径契约所需的最小线级差异。只登记必过清单中实际改动的三份测试文件，不附运行日志。

## `src/tests/t_workflow/test_connection_flow_retry.py`

| 位置 | 变更 | 理由 |
|------|------|------|
| 新增 `_handoff` / `_persist` / `_artifact_body` | 编排三角色 executor 回合须合法 `status=done`+`artifacts` 并落盘 `submit.json` | 替换 HEAD 的 `submit=None`（P5 宿主不再视为交卷） |
| `Script.run_turn` | `submit_path` 自动 `_persist` | 与宿主读归档 submit 契约一致 |
| 多处 `TurnResult(submit=None)` → `_handoff(...)` | 同上 | 不改连接重试 / abort 断言语义 |
| `_outcome` | 增加 `repo_root=REPO` | 加载 REPO 工作流与真产线一致 |

## `src/tests/t_workflow/test_lci_simple100.py`

相对 HEAD 仍保留的 `_persist_submit` 等，与 connection 同源：合法 `done`+产物路径写入，替代隐式无 submit。

## `src/tests/t_workflow/test_review_claims_gate.py`

| 位置 | 变更 | 理由 |
|------|------|------|
| `_bom_trio_wf` executor | 恢复 HEAD 内联 `prompt: 写` + `write.produces: true` | HEAD 拓扑；P5 done schema 要求 `artifacts` |
| `test_reviewer_approve_rejected_on_unmatched` | `node_checklist_path(wf_root / "workspace", "bom")` | checklist 落在 workspace 下（layout 契约） |
| 同上 | 预置 checklist + `claims_body` 字符串（非 `submit=None`） | 恢复 HEAD 预置形态；executor 仍由 FakeDriver 写 claims 并 handoff |

## 产品侧（非测试放宽，供对照）

- `node_exits.terminal_outcome`：terminate 优先 `submit.reason`
- `node_graph`：`produce_invalid` 不再立即终态，改为 host_checks 反馈
- `outcome_effects` / `node_graph`：reject 回溯清 `pending_redo`；送审重置 `review.mode`
- 批准路径对空 / 空白 `target_digest` 仍 fail-closed

## 未改断言的既有失败（已审局限）

以下两则不在上述三文件中，P5 也未改其断言，验收时保持真实失败：

- `test_plan_isolation.py::test_gui_plan_saved_under_artifacts_plan`（L20）：`plan_path(..., workflow="full-lca")` 返回 `main_plan.yaml`，测试期望 `main_plan.md`
- `test_service.py::test_start_status_and_plan`（L32）：`FileNotFoundError` 读取 `main_plan.md`；运行成功后正文写在 `main_plan.yaml`

二者是测试期望与产品默认扩展名不一致（`Workflow.plan_file` / `plan_path` 自 2026-10-27 起为 yaml）。不得为全绿改断言。
