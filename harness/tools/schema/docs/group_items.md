# 把已有行标为汇总和分项

已登记行补分组用 `schema.group_items`。`total_id` 指向汇总行，`component_ids` 列出直属分项。按委托指定计入层级。汇总用于核查、分项计入时选 `map_as="components"`。汇总计入、分项用于核查时选 `map_as="total"`。

```json
{"total_id":"E0","component_ids":["E1"],"map_as":"components"}
```

编号取自主稿已有行。一次提交新的汇总与分项改用 `schema.add_grouped_flows`。

原件没有汇总值时，先按公式和输入登记推算流或采用有依据的计算回执，再用 `schema.group_items` 按已有 ID 分组。分组保留汇总行已有的上级。未换算的观测和无流向参数不能改作汇总或分项。
