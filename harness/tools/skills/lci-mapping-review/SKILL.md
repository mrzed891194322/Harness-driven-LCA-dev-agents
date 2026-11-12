# LCI 背景库映射 · 04 reviewer

1. 读 executor checklist 与 `artifacts/mapping/mapping.json`。
2. 逐字核对每个 `process_name` 是否存在于题面 picklist（禁止包容错拼写）。
3. 反证闸门：列出最强未被选中的 picklist 项及排除依据；若 executor 未论证则 `reject`。
4. `approve` 仅当 picklist 合规且反证闸门满足；否则 `reject` 并一次列全 issues。
