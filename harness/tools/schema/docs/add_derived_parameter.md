# 登记手工推算参数

无流向的手工推算参数用 `schema.add_derived_parameter`。须填 `basis`、`formula` 和 `inputs`，不含 `exchange`，不带 `calculation_id`。

```json
{"id":"D3","flow":"运行时长","process":"涂布","kind":"time","basis":"batch","quantity":6,"unit":"h","ref":"S1#L5","formula":"h","inputs":[{"name":"h","quantity":6,"unit":"h","ref":"S1#L5"}]}
```

计划指定情景时补 `scenario`。已有计算回执时改用 `schema.adopt_calculated_parameter`。

结果 `quantity` 可省略，由工具按公式计算。每个输入变量都须入式。已有行只填 `name` 和 `item_id`，未入稿的中间回执填 `name` 和本轮有权读取的 `calculation_id`。直接输入给 `name`、`quantity`、`unit`，原件定位可写 `S1#L3`。每个输入都已注明依据时，推算行本身可省略 `ref`。
