# 登记缺量原始流

其他基准的缺量原始流用 `schema.add_missing_observations`，填写 `basis` 和 `exchange`。 `missing` 只照录原件中的标记或原话，解释另填可选的 `reason`。单独的横杠可以是缺量标记，负数和编号中的横杠不算。

```json
{"rows":[{"id":"M2","flow":"水","process":"清洗","kind":"water","basis":"day","exchange":"external_input","ref":"S1#L7","missing":"日报缺当日用水量"}]}
```

计划指定情景时补 `scenario`。有数值时改用 `schema.add_observations`。
