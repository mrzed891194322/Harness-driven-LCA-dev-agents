# 一个 Pi 角色回合

1. `planning._assignment` 将节点职责、动作、联系人、交卷权、本轮计划、模型和补充提示装配成岗位说明。预览展示此次配置。
2. `runtime.run_node` 从指定的入口角色开始。每个角色有独立会话。`pi.launch_spec` 生成角色的工具名单和资料读取范围。通用 Shell 与任意文件写入均不开放。
3. `control.descriptors` 按权限生成操作。调用时控制服务再次核对身份、参数与回合状态。不向模型提供原件路径或 Pi 原生文件工具。宿主为独立 PDF 服务绑定本轮资料清单和摘要。短编号只在本轮有效。图片输入能力由模型声明，纯文本模型收到补料提示。具备渲染权限的角色可按整页相对坐标放大局部。计算 MCP 按岗位单独配置，无需资料路径。
4. `backend.pi_client` 连接 `src/pi-runtime`。宿主使用本机配置提供模型与凭据。控制服务核对并记录 `send`、`pause` 和 `deliver`。拒收时由 Agent 自己决定如何继续。
5. 任务的长期记录在 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。点击「继续本次运行」后有新的运行编号和会话，不延续上一次模型上下文。

这些限制由运行时和工具接口执行。接入自定义 MCP 时应单独审查该进程能接触的文件、凭据、网络与返回内容。

[排查一次会话](../../../.agents/skills/code-dev/references/debug.md) · [工具授权](MCP_TOOLS.md) · [工作区与归档](ARTIFACTS.md)
