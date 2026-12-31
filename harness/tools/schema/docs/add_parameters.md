# 登记无流向参数

无流向参数用 `schema.add_parameters`。每行须填 `basis`，不含 `exchange`。例如运行时长

```json
{"rows":[{"id":"H1","flow":"运行时长","process":"涂布","kind":"time","basis":"batch","ref":"S1#L5","value":6,"unit":"h"}]}
```

参数可保留速率或计数单位。计划指定情景时补 `scenario`。缺量改用 `schema.add_missing_parameters`。
