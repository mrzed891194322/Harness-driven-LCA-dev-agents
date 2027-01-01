# 一次提交小计与分项

小计及其直属分项用 `schema.add_grouped_subtotal`。`total.parent_id` 指向已有最上层汇总行。

```json
{"total":{"id":"E2","flow":"电","process":"涂布","kind":"energy","exchange":"external_input","ref":"S1#L11","value":6,"unit":"kWh","map_as":"components","parent_id":"E0"},"components":[{"id":"E3","flow":"电","process":"涂布","kind":"energy","exchange":"external_input","ref":"S1#L12","value":6,"unit":"kWh"}]}
```

先登记最上层汇总，再提交小计。上级选择按下级计入时，本级 `map_as` 选 `total` 计入小计，选 `components` 计入分项。计划指定情景时在各行补 `scenario`。

原件没有汇总值时，先按公式和输入登记推算流或采用有依据的计算回执，再用 `schema.group_items` 按已有 ID 分组。分组保留汇总行已有的上级。未换算的观测和无流向参数不能改作汇总或分项。
