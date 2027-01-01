# 登记手工推算原始流

其他基准的手工推算原始流用 `schema.add_derived_observation`。须填 `basis`、`exchange`、`formula` 和 `inputs`，不带 `calculation_id`。

```json
{"id":"D2","flow":"水","process":"清洗","kind":"water","basis":"day","exchange":"external_input","quantity":4,"unit":"kg/d","ref":"S1#L4","formula":"q","inputs":[{"name":"q","quantity":4,"unit":"kg/d","ref":"S1#L4"}]}
```

计划指定情景时补 `scenario`。已有计算回执时改用 `schema.adopt_calculated_observation`。

结果 `quantity` 可省略，由工具按公式计算。每个输入变量都须入式。已有行只填 `name` 和 `item_id`，未入稿的中间回执填 `name` 和本轮有权读取的 `calculation_id`。直接输入给 `name`、`quantity`、`unit`，原件定位可写 `S1#L3`。每个输入都已注明依据时，推算行本身可省略 `ref`。
