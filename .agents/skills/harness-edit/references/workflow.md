# 一句话生成个人工作流

示例需求为“用原始台账建立工业用水清单，由主编按需找核算员复核换算，仍由主编交卷”。参考 [工作流文件](../templates/harness/workflows/water-audit.yaml) 和 [节点文件](../templates/harness/nodes/water-audit/node.yaml)。

在 ID 未被使用时，将这两份文件按相对位置复制到 `.local/harness/`。本示例只依赖已有的 `foreground` 类型及 `normalize-foreground` 转换节点，不需要安装示例 MCP。

## 工作流

文件 `workflows/<id>.yaml` 声明 `id`、`title`、`target`、可选 `description` 和 `fields`。每个计划字段提供 `id`、`label`，可附 `required` 及 `placeholder`。按用途增加 `prepare: {external: normalize-foreground}`。用户明确选择外部资料才会前置转换。直接使用原始证据或已标准化清单时不插入。

## 节点

`nodes/<id>/node.yaml` 声明 `id`、`title`、`output`、`entry`、`agents` 和 `delivery.by`。`output` 是已注册的类型 ID。使用外部清单做映射时声明 `inputs: {inventory: foreground}`，输入只读。每轮只有一个可写的输出主文件。`budget` 是角色回合预算。

每个角色声明 `task`，按需列出 `contacts`、`tools`、`model` 和 `write`。只读角色省略 `write`，多位作者可以共用 `write: [foreground]`。长角色可写作 `editor: {file: agents/editor.yaml}`，实际文件位于本节点目录内。单人节点可省略 `delivery`。

入口需能联系所有角色，每人都有直接或间接联系交卷人的路径。联系人列表定义可能的收件人，执行时可只走部分路径。改交卷人时同步核对岗位描述，确认原角色在预览中失去该工具。

## 验证

- 文件或目录 ID 与配置一致，使用独立 ID，避开 `input-` 保留前缀、同名定义和符号链接。
- 从预览中核对两种输入是否对应一或两个节点。
- 通过 `read(source=短编号)`、`read(input=输入名)` 或独立 PDF 工具读取资料。使用 `read()` 和 `edit` 处理本轮稿件。按岗位用 `review: true` 授权登记复核意见。配置中无需写回存路径。
- 在测试中模拟作者自行修正和请求同事协助，分别检查只改一份稿、拒收可继续、最终只有一个成功版本。
