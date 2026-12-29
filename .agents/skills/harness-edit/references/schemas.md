# 复用或增加 Schema

可用定义见 `harness/schemas/`。文件名 `<id>.json` 的名称部分用于节点 `output`。例如 `foreground` 对应 `foreground.json`，其数据内的 `type` 为 `foreground@5`。旧版 @1、@2、@3、@4 冻结在 `legacy/`，只用于读取已有输入。

- 使用 JSON Schema Draft 2020-12。复用片段放在同一文件的 `$defs`，通过 `#/$defs/...` 引用。避免外部引用。
- 先核对现有类型是否已能表达目标。研究假设、分工和角色写入范围分别属于计划和节点配置。改变交付格式才需要新的数据类型。
- 业务节点通常从包含 `id`、`type`、`context`、`coverage`、`gaps`、`data.items` 的稿件开始。个人类型若另有结构，应说明如何从默认初稿建立所需字段，确保旧版可作为同类型修订起点。
- 统一入口 `backend.lca.definitions.validate` 检查结构。内置类型另核对行 ID 与来源、清单和候选引用。自定义类型不会自动获得这些额外检查。需要新增代码级校验时注明范围。
- 新增合法、缺关键字段、错类型、缺依据和空结果样例。核对首版交付和载回修订。数量和单位分开保存，缺失不填零，保留原值、出处、推算输入和假设依据。

新稿类型优先取输出 Schema 的 properties.type.const。每个节点直接读取所选资料。参考 [mapping@4](../../../../docs/architecture/ARTIFACTS.md#背景映射交付) 分别设计原件定位与已有版本引用，明确部分结果和无数据的交付条件。

## 映射

供方选择和计入分开。保留历史 Schema。需用只读 `inspect_provider` 查证所选项，换算用具名输入计算。待核可交付，只有本轮核验后的 `ready` 行进入版本清单。业务假设写在计划与解释中，不按特定物料、案例编号、地区或供应过程名称决定采用。检查同单位但计量口径不同、独立用量共享供方、缺证及边界冲突等对照。

## 前景清单

非空交付需给出 `reference_flow` 的名称、数量和单位。每行声明 `role`。独立流 `flow`、汇总 `total` 和分项 `component` 写 `direction`、`exchange` 和交付基准下的量。其他基准的流用 `observation`，保留方向、交换类别和原单位，不参与映射。参数 `parameter` 可用速率，不填方向与交换类别。

- 汇总行必填 `map_as=total` 或 `components`，后者至少要有一条 `parent_id` 指向它的分项或小计。小计仍是汇总，任何上级选总量均排除下级。映射只能将独立流和选中口径的行标为 `matched` 或 `proxy`。分组不代表计算依赖。
- 每个原件读数单列一条 `origin=source`，用单项 `fields`、完整 `ref` 和 `raw={value,unit}`。另用 `correction={value,actor,reason,decision}` 记录同单位修正，仅 `adopted` 才取修正值。参见[读数示例](../../../../docs/architecture/ARTIFACTS.md#原件读数和修正)。
- 推算已知量用 `origin=derived`，记录 `ref`、`formula` 与 `inputs`。输入用 `observation` 指向本行读数字段，或用 `item_id` 指向本清单另一条 `known` 行。二者互斥，不允许自引或循环引用。沿用被引值和单位，取未舍入值时同时引用被引行采用的 `calculation_id`。
- 采用[计算工具](tools.md#计算工具)的结果时，把最终回执 ID 填入 `trace.calculation_id`，照录回执公式和展开的输入，数量与单位保持一致。跨行优先按 `item_id` 计算，已采用的回执不能脱离行单独引用。手工推算可无 ID，仍需非空输入。科学判断由人或 Agent 负责。

核签不得由作者填入 `trace.review`。岗位挂载 `read` 和 `review` 后可读取主稿并用 `review` 记录意见。核对回执中的角色、修订号及 `same_revision`。
