# 把已有行标为汇总和分项

已登记行补分组用 `schema.group_items`。`total_id` 指向汇总行，`component_ids` 列出直属分项，`map_as` 选 `total` 或 `components`。

```json
{"total_id":"E0","component_ids":["E1"],"map_as":"components"}
```

编号取自主稿已有行。一次提交新的汇总与分项改用 `schema.add_grouped_flows`。
