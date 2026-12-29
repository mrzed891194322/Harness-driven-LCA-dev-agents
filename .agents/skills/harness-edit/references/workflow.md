# 创建个人节点

[双人示例](../templates/harness/nodes/water-audit/node.yaml)展示如何用原始台账建立工业用水清单。把整个 `water-audit` 节点目录复制到 `.local/harness/nodes/`。此示例复用前景清单的输出类型。按需一并复制[前景清单公共提示](../../../../harness/nodes/foreground/common.md)到新目录，也可自行编写。

## 节点声明

`node.yaml` 中的 `id` 与目录名一致。`title` 和 `description` 在面板中展示。`output` 取已注册的 Schema ID。`entry` 指定先开始的成员，`agents` 列出成员 ID。可选 `inputs: {inventory: foreground}` 允许显式复用只读前景清单。每个 `fields` 元素提供 `id` 和 `label`，按需设置 `required`、`placeholder` 或 `options`。本阶段每次只选一个节点。

## 岗位与工具

每个成员只有一份 `agents/<id>.yaml`。`task` 描述专业责任，`tools` 按真实服务名列出操作。可选 `model` 提供默认模型，`contacts` 限定 `send` 的对象。本轮计划可补充岗位提示和模型，不改变工具。单人示例见[配置位置](../../../../docs/guide/lang_CN/harness.md)。

- 主稿用 `harness_control` 下的 `read: [draft]`，按需在同一列表增加 `source`、`input`、`receipt`。实际只调用一个 `read`，按参数选择目标。涉及 PDF 另挂 `file_reader: [pdf_read]` 等具体操作。
- `edit` 授权通用编辑。只有补充备选的职责时，可挂 `map_candidates` 和 `read`，不挂 `edit`。采用供方无需先登记候选。其余操作见[工具说明](../../../../docs/architecture/MCP_TOOLS.md)。
- 一个成员挂 `deliver`。复核意见由挂 `review` 的成员登记。入口、编辑、复核、查库和交卷可按需组合，不要求使用示例中的岗位名或次序。
- `shared_write` 和 `shared_read` 分别授予创建、读取共享临时材料的能力。按需通过 `send` 交接文件编号。不会自动转存长消息或执行文件。

## 验证

在仓库根执行 `python src/scripts/doctor.py`。面板中检查输入、入口、允许的联系人、实际操作和交卷权。用不同输入模式预览同一个节点，核对 `read` 的可用目标和建行方式。更新配置后重新预览。旧版内联配置和个人旧计划可继续读取，新节点只使用成员列表和工具挂载。
