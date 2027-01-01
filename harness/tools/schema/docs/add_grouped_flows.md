# 一次提交汇总与分项

最上层汇总及其直属分项用 `schema.add_grouped_flows` 一次提交。`total` 须含 `map_as`，`components` 为 1 至 20 行。例如电耗总量与分项

```json
{"total":{"id":"E0","flow":"电","process":"涂布","kind":"energy","exchange":"external_input","ref":"S1#L9","value":10,"unit":"kWh","map_as":"total"},"components":[{"id":"E1","flow":"电","process":"涂布","kind":"energy","exchange":"external_input","ref":"S1#L10","value":6,"unit":"kWh"}]}
```

`map_as` 选 `total` 计入汇总，选 `components` 计入下级。计划指定情景时在各行补 `scenario`。已有行补分组改用 `schema.group_items`。

原件没有汇总值时，先按公式和输入登记推算流或采用有依据的计算回执，再用 `schema.group_items` 按已有 ID 分组。分组保留汇总行已有的上级。未换算的观测和无流向参数不能改作汇总或分项。
