# 复用或增加 Schema

可用定义见 `harness/schemas/`。文件名 `<id>.json` 的名称部分用于节点 `output`。例如 `foreground` 对应 `foreground.json`，其数据内的 `type` 为 `foreground@3`。

- 使用 JSON Schema Draft 2020-12。复用片段放在同一文件的 `$defs`，通过 `#/$defs/...` 引用。避免外部引用。
- 先核对现有类型是否已能表达目标。研究假设、分工和角色写入范围分别属于计划和节点配置。改变交付格式才需要新的数据类型。
- 业务节点通常从包含 `id`、`type`、`context`、`coverage`、`gaps`、`data.items` 的稿件开始。个人类型若另有结构，应说明如何从默认初稿建立所需字段，确保旧版可作为同类型修订起点。
- 统一入口 `backend.lca.definitions.validate` 检查结构。内置类型另核对行 ID 与来源、清单和候选引用。自定义类型不会自动获得这些额外检查。需要新增代码级校验时注明范围。
- 新增合法、缺关键字段、错类型、缺依据和空结果样例。核对首版交付和载回修订。数量和单位分开保存，缺失不填零，保留原值、出处、推算输入和假设依据。

目前的前置转换只生成前景清单。若自定义目标既不使用清单输入也不输出前景清单，不能直接引用该转换节点。

## 前景清单

非空交付需给出 `reference_flow` 的名称、数量和单位。每行用 `exchange` 标明对外交换、内部流、排放、废物或未知。已知量的最终单位不得写成日耗或小时流量，原件的每个读数单列一条 `origin=source`，用单项 `fields`、完整 `ref` 和 `raw={value,unit}`。另用 `correction={value,actor,reason,decision}` 记录同单位修正，仅 `adopted` 才取修正值。`derived` 记录实际计算的 `inputs`、`formula`、`ref`，输入用 `observation` 引用本行读数字段名。参见[读数示例](../../../../docs/architecture/ARTIFACTS.md#原件读数和修正)。科学判断和缺口仍由人或 Agent 负责。旧版定义仅作输入检查。

核签不得由作者填入 `trace.review`。岗位配置 `review: true` 后可读取主稿并用 `review` 记录意见。核对回执中的角色、修订号及 `same_revision`。
