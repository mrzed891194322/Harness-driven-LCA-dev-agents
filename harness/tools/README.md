# MCP 工具

[file_reader](file_reader/) 独立处理授权 PDF 的分页、检索和整页或局部渲染。

[calculation](calculation/) 支持直接算式、具名变量及同量纲换算。按岗位分别授权 `calculation.evaluate` 和 `calculation.convert`。用 `calculation_id` 引用精确结果，见[计算回执](../../docs/architecture/ARTIFACTS.md#计算回执)。

[control_openlca](control_openlca/) 提供数据库操作。内置映射节点只给 search 角色开放七项只读操作，包含供方证据核对。[_adapter](_adapter/) 读取各包的 `.mcp.json` 和 `harness.yaml`。每个目录声明一个同名 stdio 服务。岗位在 `tools` 下按服务名选择操作，例如 `calculation: [evaluate, convert]`。CLI 可在 MCP 内部实现。`shared/` 是共享代码。

[系统控制服务](../../src/backend/lca/control.py) 根据岗位单独注入。它绑定项目、主稿、修订号和身份，负责主稿和非 PDF 资料读取、编辑、预检、复核登记、联系、暂停及交卷。业务工具无权增加控制权限。`harness_control` 下的 `read: [draft, source, input, receipt]` 声明一个读取工具允许的目标，`inspect_schema` 是另一个操作。配置见[映射示例](../nodes/mapping/agents/editor.yaml)。

参看[开发示例](../../.agents/skills/harness-edit/references/tools.md)。个人工具放 `.local/harness/tools/`，先审查实现再注册。`npm run doctor` 检查声明，实际服务另行联调。
