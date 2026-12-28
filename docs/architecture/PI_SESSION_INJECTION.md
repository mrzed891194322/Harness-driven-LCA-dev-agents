# 一个 Pi 角色回合

1. `planning._assignment` 结合节点职责、允许的控制动作、联系人、交卷权、模型、计划和个人提示生成岗位说明。预览展示本轮装配。
2. `runtime.run_node` 从当前角色及其消息开始。每个角色有自己的会话记录。`pi.launch_spec` 创建本回合的模型参数、文件读取范围、精确工具名单和上下文绑定。通用 Shell 与任意写路径不开放。
3. `control.descriptors` 决定控制操作。调用时再次核对权限、参数与回合状态。获准读取的原件按所选 ID 提供。附件中的文字属于研究证据，不能扩大权限。
4. `backend.pi_client` 连接 `src/pi-runtime`。成功接受的动作写入回合记录。`send` 与 `pause` 完成本回合，正式交付以持久化的项目接收记录为准。拒收不会替 Agent 选择下一步。
5. `runs/<运行>/nodes/<执行标识>/` 内保存角色记录、游标和回合材料。调试时核对具体角色的上下文及回执，勿把用户资料和凭据复制到公共日志。

[排查一次会话](../../.agents/skills/code-dev/references/debug.md) · [工具授权](MCP_TOOLS.md)
