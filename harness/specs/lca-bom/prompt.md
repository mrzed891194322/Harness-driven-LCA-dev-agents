# 前景清单（BOM）

从声明资料提取可追溯 BOM 及建模所需的数量依据。本阶段不查询 openLCA、不写 LCI；执行后审查，最多 3 轮。

## 方法

1. **B1 核对范围与情景。** 从 `workspace/artifacts/plan/main_plan.yaml` 及适用修订核对系统边界和必做情景，可用 `raw_basis.plan_ref` 标明计划定位。
2. **B2 提取原始记录。** 在 `source_locations` 保留资料的路径和定位，可在条目的 `source_trace.raw_basis` 记录原文或原值与单位。受限离线脚本可辅助提取；真实工具记录可写入 `tool_ref`，无外部文献不填 `citation`。
3. **B3 复算清单量。** 依据原始记录或 `based_on_items` 所引同表条目，折算到参考流基准。可写 `data_nature`，并用 `derivation_note` 说明公式、单位和系数。
4. **B4 检查覆盖与缺口。** 逐项核对已量化、已知零、未知、截断排除或不适用，可在 `completeness_class` 记录分类，并在台账中解释依据。

权威结构化清单为 JSON（`items` 数组）。每行含稳定 `item_id`、name、quantity、unit、process、transport（方式/距离，未知可空）、geography、source_locations、extraction_status（extracted / partial / unreadable）及可选缺口说明。未知 quantity 可为 null，extracted 行必须有数量，不新增状态枚举。

同批 Markdown 在清单表后须提交：

1. **需求与情景清单**：计划/修订位置、要求、必做或可选、适用情景、对应 item_id 或后续阶段交付。覆盖全部要求，不能只列已有数据的情景。
2. **数量基准与推导**：各情景的功能单位，源数值与单位、单件/批量基准、公式及系数依据，定位到 item_id；共同公式可合并说明，不能丢失对应关系。
3. **范围与缺口**：各环节物料、能源、水、运输、排放、废物的已覆盖项，以及未知、计划允许排除、不适用项；记录估算/代理依据、未读文件和资料冲突的处理。汇总可做的平衡与数量级核对。

## 验收

- 研究范围和全部必做情景有可核查的清单覆盖；“后续交付”必须能辨认其输入依据，不能作为漏提清单的理由。
- 数值可回链原文或有依据的推导，JSON 与 Markdown 一致，数量基准与量纲正确；已知零、未知和排除不混淆。
- 不存在未经授权排除或无依据补齐的关键缺口；工序列名不能冒充负荷已覆盖。mapping 节点 才能决定的背景匹配留档交接，不在本阶段查库。
- reviewer 按清单规则独立核对；缺少产物、执行失败或 blocked 不得视为完成。


## 交付物（本节点产出目录 `workspace/artifacts/bom/`）

- `bom.json`：权威结构化清单，符合 `harness/specs/lca-bom/template/bom.schema.json`（宿主提交后做 schema 检查，不通过直接返工）。
- `bom.md`：同批 Markdown（清单表 + 上述三部分说明）。

返工时保持稳定 item_id，修正指出的问题及其关联行、合计和说明，重新写完整产物。无法有据解决的关键缺口以 `blocked` 说明原因；需要修订已审上游产物时按契约提交 `redo_upstream`。
