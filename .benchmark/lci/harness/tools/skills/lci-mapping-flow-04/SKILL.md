# LCI 背景库映射 · 04 executor

判断口径用已注入的 PCFBench mapping 规则。本技能只规定怎么选定一个清单名并写入最小产物。决策记录按已挂技能 `pcfbench-executor-note` 写到执行者 `notes.md`。

1. 读 `<plan>` 的材料与上下文。清单文件是 `harness/knowledge/inputs/ecoinvent_picklist.jsonl`。可用 `search_ecoinvent`（关键词和/或实时向量查询）与 `inspect_ecoinvent`，也可直接读该文件。不查询 openLCA，不读 truth/ 或 options.json。
2. 检索结果只是候选，不是结论。排名靠前（含第一名）不能单独证明该名称正确，也不要因为某条更靠后就自动丢弃。
3. 题面写明的物态、溶解性、等级、用途或客户上下文，优先于只靠局部结构或商品名相似的候选。题面没有支持更窄活动时，允许选用能代表该材料的合理代理。题面明确要求更窄范围时，不要用更宽的近邻顶替。题面没有写出的用途，不能单独当作排除证据。
4. 写产物前在决策记录中记下：考虑过的候选、inspect 要点与检索式、选定的 `reference_product_name`，以及最强未选候选和排除它的证据。交付物里的 `process_name` 必须与该名称逐字相同。记录不是交付物。
5. 只写 `artifacts/mapping/mapping.json`。`items[]` 的 `process_name` 必须是 picklist 中的逐字名称，可选 `item_id`。不要附加 schema 未列出的字段，不要写配额清单。写完后按角色契约调用交卷工具 `mcp__harness_work__submit`，以 `done`（`summary` + `artifacts`）交回编排者。
6. 返工时按 `<rework>` 修改产物里的名称或字段，并改决策记录里被点名的部分，不要只改说明。
7. 关键词检索的默认上限是 25，与显式传入 25 相同。不要为了少看几条而改小上限。查询写明废物、原生或再生时按该意图排列；不要把合理的再生目标一律降权。名称命中不足时，结果会补上 `product_information` 中的命中，去重后仍不超过该上限。向量检索的认证方式不变。
8. 决策记录里保留 1–3 个可接受名称和具体排除条件。这不是预先给定的正确名称集合。交付物仍只写选定的一个逐字 `process_name`。
9. 没有与特种复合配方逐字相同的条目时，把通用兜底和最贴近的专名连同 `product_information` 并排比较，不得无条件改用通用兜底。商品名只说明商业称呼，加工形态只说明制造阶段，按这两类核查，不要写具体商品到条目的对照表。
10. 可调用只读 `check_picklist`。参数只能是题面、候选名和交付路径。风险是待核实，不决定 `process_name`。
