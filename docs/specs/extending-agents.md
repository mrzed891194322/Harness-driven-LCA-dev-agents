# 扩展 Agent（P6）

仅用 **spec 包 + agent 模板 + 节点 flow 出边** 即可挂载新角色，无需改核心 Python 模块。

## 步骤

1. 在宿主授权的 spec 扫描目录内新建 spec 包，`spec.yaml` 声明 `delivery.form`（`workspace` / `receipt` / **`results`**）。
2. 新建 agent 模板 YAML：`spec: <包路径>`、`deliver.submit: artifact`。
3. 在节点 `flow.edges` 增加出边：`orchestrator` 使用 `when: assign_<角色>`（匹配 orchestrate 的 `^assign_.+$` pattern）；results 助手使用 `report` / `blocked` 回边并写 `max`。

## `results` 形态

- 写入：`artifacts/_results/<run_key>/<agent>/`（由宿主授予写 glob）。
- 交卷：`report` 携带 `result_path`（必须在结果区内）+ `summary`；宿主与 MCP 双跑 `forms.py` 检查。
- 快照：`workspace/runs/<run_key>/results/<round>-<agent>-<sha8>.json`；登记在节点状态 `results[]`。
- 消费：目标 agent 用户消息含 `<result>` 块；不进入 artifacts 清单、结果页或下载包。
- **I2**：绑定 `results` 形态的 agent **不得**有 `to ∈ {done, failed, blocked, redo_upstream}` 的边（加载期 `ConfigError`）。

## 编排 `assign_*`

`harness/specs/orchestrate` 中 `assign_dispatch.pattern: ^assign_.+$` 会为 flow 里未具名认领的出口（如 `assign_searcher`）自动并入 binding enum；默认三角色工作流不含这些边，**binding 快照不变**。

## 测试配置

- 夹具：`src/tests/fixtures/spec_roots/ext/`、`src/tests/fixtures/workflows/ext/`。
- 可选：`layout.append_spec_scan_dirs(...)` 追加 short-id 扫描根（测试专用）。