# 登记缺量原始流

其他基准的缺量原始流用 `schema.add_missing_observations`。须填 `basis`、`exchange` 和照录的 `missing`，不填数字。

```json
{"rows":[{"id":"M2","flow":"水","process":"清洗","kind":"water","basis":"day","exchange":"external_input","ref":"S1#L7","missing":"日报缺当日用水量"}]}
```

计划指定情景时补 `scenario`。有数值时改用 `schema.add_observations`。
