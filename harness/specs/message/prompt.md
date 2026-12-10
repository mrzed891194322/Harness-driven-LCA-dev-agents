节点内通讯只有一种消息（`send` 工具）。字段：

- `to`：接收方 agent id。子 agent 只能发给本节点编排者；编排者发给某个子 agent。
- `intent`：`dispatch`（编排者派活，含返工转派）/ `report`（子 agent 回报）/ `review`（reviewer 复核意见，必带 `verdict`）/ `blocked`（子 agent 卡住，必带 `reason`，至少 20 字）。
- `for_spec`：本节点产物 spec id（`{{for_spec}}`）。
- `body`：正文。派活时写清目标、要求和验收标准；回报时写做了什么、产物位置、未决不确定处。
- `files`（可选）：`[{path, mode, note}]`，`path` 相对 workspace。`ro` 让接收方获得该文件的读权；`rw` 只能是接收方已声明写权的路径。
- `verdict`（仅 review）：`{decision: rework, target: <worker id>, issues: [{where, problem, expected}]}` 或 `{decision: allow_submit, comment?}`。

`from`、`round`、`sent_at` 由宿主填写。一次被接受的 `send` 结束你本回合。
