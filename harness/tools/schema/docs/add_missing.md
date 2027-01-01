# 登记缺量流

缺量流用 `schema.add_missing`，不填 `value` 或 `unit`。 `missing` 只照录原件中的标记或原话，解释另填可选的 `reason`。单独的横杠可以是缺量标记，负数和编号中的横杠不算。

```json
{"rows":[{"id":"M1","flow":"溶剂","process":"涂布","kind":"material","exchange":"external_input","ref":"S1#L6","missing":"-","reason":"台账未给出当期用量"}]}
```

计划指定情景时补 `scenario`。有数值时改用 `schema.add_flows`。
