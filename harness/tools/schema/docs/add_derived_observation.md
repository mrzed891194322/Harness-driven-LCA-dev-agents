# 登记手工推算原始流

其他基准的手工推算原始流用 `schema.add_derived_observation`。须填 `basis`、`exchange`、`formula` 和 `inputs`，不带 `calculation_id`。

```json
{"id":"D2","flow":"水","process":"清洗","kind":"water","basis":"day","exchange":"external_input","quantity":4,"unit":"kg/d","ref":"S1#L4","formula":"q","inputs":[{"name":"q","quantity":4,"unit":"kg/d","ref":"S1#L4"}]}
```

计划指定情景时补 `scenario`。已有计算回执时改用 `schema.adopt_calculated_observation`。

每个输入变量都须在公式里使用。输入的 `ref` 可直接写 `S1#L3`，工具保存完整资料编号。
