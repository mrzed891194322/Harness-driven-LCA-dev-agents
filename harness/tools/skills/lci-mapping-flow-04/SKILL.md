# LCI 背景库映射 · 04 executor

判断口径用已注入的 PCFBench mapping 规则。本技能只规定怎么选定一个清单名并写入最小产物。

1. 读 `<plan>` 的材料与上下文。全量 picklist 在 knowledge `ecoinvent_picklist.jsonl`。可用 `search_ecoinvent`（关键词和/或实时向量查询）与 `inspect_ecoinvent`，也可直接读该文件。不查询 openLCA，不读 truth/ 或 options.json。
2. 检索结果只是候选，不是结论。排名靠前（含第一名）不能单独证明该名称正确，也不要因为某条更靠后就自动丢弃。
3. 题面写明的物态、溶解性、等级、用途或客户上下文，优先于只靠局部结构或商品名相似的候选。题面没有支持更窄活动时，允许选用能代表该材料的合理代理。题面明确要求更窄范围时，不要用更宽的近邻顶替。题面没有写出的用途，不能单独当作排除证据。
4. 只写 `artifacts/mapping/mapping.json`。`items[]` 的 `process_name` 必须是 picklist 中的逐字名称，可选 `item_id`。不要附加 schema 未列出的字段，不要写 checklist，不要调用 submit。写完后结束本回合。
5. 返工时按 `<rework>` 修改产物里的名称或字段，不要只改说明。
