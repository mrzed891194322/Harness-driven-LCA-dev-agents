本规格定义不直接承担节点 `produces` 终态交付的执行型助手回执契约（`delivery.form: receipt`，路由字段 `status`）：
- `done`：完成当前交办工作并交回调度角色，必填非空 `summary`；可选非空字符串 `handoff`（提供时不得为纯空白，宿主作为 `<handoff>` 块转发给下一跳）。
- `blocked`：缺少必要输入、权限或关键前提无法继续时的受控逃生出口，必填 `reason`。
