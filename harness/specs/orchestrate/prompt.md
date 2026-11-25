本规格定义编排中枢回执契约（`delivery.form: receipt`，路由字段 `status`）：
- `assign_*`（如 `assign_executor`、`assign_reviewer` 或节点流声明的 `assign_<agent>`）：派工非终态出口；可附 `summary`，向执行或辅助角色派工时可附结构化 `task` 对象（`{goal, instructions?, focus_paths?, acceptance?}`，`goal` 必填非空字符串；仅显式传入 `task` 时宿主才转发 `<task>` 块）。
- `done`：节点终态交卷，必填 `summary` 与 `artifacts`（非空路径字符串数组）。
- `blocked`：缺关键依据无法继续时的受控逃生出口，必填 `reason`。
- `redo_upstream`：符合 `<redo_policy>` 时请求回溯上游节点，必填 `target_node`、`artifact`、`field`、`evidence`、`requested_change`。
