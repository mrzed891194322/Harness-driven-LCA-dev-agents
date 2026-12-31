# 登记手工推算参数

无流向的手工推算参数用 `schema.add_derived_parameter`。须填 `basis`、`formula` 和 `inputs`，不含 `exchange`，不带 `calculation_id`。

```json
{"id":"D3","flow":"运行时长","process":"涂布","kind":"time","basis":"batch","quantity":6,"unit":"h","ref":"S1#L5","formula":"h","inputs":[{"name":"h","quantity":6,"unit":"h","ref":"S1#L5"}]}
```

计划指定情景时补 `scenario`。已有计算回执时改用 `schema.adopt_calculated_parameter`。

每个输入变量都须在公式里使用。输入的 `ref` 可直接写 `S1#L3`，工具保存完整资料编号。
