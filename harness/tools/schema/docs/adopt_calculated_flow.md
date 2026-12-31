# 采用计算回执登记流

已有本轮计算回执时，用 `schema.adopt_calculated_flow` 登记流。`quantity` 和 `unit` 由回执带入，不要手填。将示例编号换成本轮实际 `calculation_id`。

```json
{"id":"C1","flow":"蒸汽","process":"锅炉","kind":"energy","exchange":"external_input","calculation_id":"calc_0123456789abcdef01234567"}
```

须有回执读取权。计划指定情景时补 `scenario`。手工列式且不引用回执时改用 `schema.add_derived_flow`。
