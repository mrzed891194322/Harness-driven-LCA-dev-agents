# 采用计算回执登记原始流

其他基准的原始流若来自本轮计算回执，用 `schema.adopt_calculated_observation`。须填 `basis` 和 `exchange`，数量由回执带入。

```json
{"id":"C2","flow":"水","process":"清洗","kind":"water","basis":"day","exchange":"external_input","calculation_id":"calc_0123456789abcdef01234567"}
```

将示例编号换成本轮实际回执。计划指定情景时补 `scenario`。
