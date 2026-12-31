# 采用计算回执登记参数

无流向参数若来自本轮计算回执，用 `schema.adopt_calculated_parameter`。须填 `basis`，不含 `exchange`。

```json
{"id":"C3","flow":"运行时长","process":"涂布","kind":"time","basis":"batch","calculation_id":"calc_0123456789abcdef01234567"}
```

将示例编号换成本轮实际回执。计划指定情景时补 `scenario`。
