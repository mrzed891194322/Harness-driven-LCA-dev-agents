# LCI 背景库映射 · 04 executor

内容按已注入的官方 PCFBench mapping 英文口径；本技能只规定如何形成选择与交付。

1. **读题**：读 `<plan>` 的 Material 字段；全量 picklist 在 knowledge `ecoinvent_picklist.jsonl`，亦可用 `search_ecoinvent` / `inspect_ecoinvent`（二选一或并用）。不遍历仓库、不查询 openLCA。勿读 `options.json` 或 truth/ 金标。
2. **列候选**：保留至多 3 个逐字 `reference_product_name`，按与题面贴近度排序。
3. **写 checklist**：写 `workspace/runs/lci-mapping-04/executor/checklist.json`：`candidates`（名称数组）、`best_match`、`reason`（一句依据）。
4. **写产物**：写 `artifacts/mapping/mapping.json`，`items[]` 每项 `process_name` 必须逐字来自 picklist；`selection_reason` 说明选择依据。无法选定时 `process_name` 弃权说明须符合 spec。
5. **返工**：逐项回应 reviewer `issues`，同步 checklist 与产物。记录实质改动，不靠改措辞消除缺口。
