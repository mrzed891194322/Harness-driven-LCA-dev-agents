本规格定义审核裁决回执契约（`delivery.form: receipt`，路由字段 `verdict`）：
- `approve`：当前交付物满足 `<plan>`、交付规格与门禁要求（可选 `summary`、`comment`；有待处理回溯请求或门禁未清零时不得 `approve`）。
- `reject`：存在必须返工的问题，必填非空数组 `issues`（每项为含非空字符串 `where`、`problem`、`expected` 的对象，可选 `comment`），宿主转发为 `<rework>`。
- `approve_redo_upstream`：仅当存在待审回溯请求且符合 `<redo_policy>` 时批准回溯（可选 `comment`）。
- `terminate`：问题无法通过本节点返工解决时终止，必填 `reason`（≥20 字，可选 `comment`）。
