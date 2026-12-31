# 登记缺量参数

缺量的无流向参数用 `schema.add_missing_parameters`。须填 `basis` 和照录的 `missing`，不含 `exchange`，不填数字。

```json
{"rows":[{"id":"M3","flow":"运行时长","process":"涂布","kind":"time","basis":"batch","ref":"S1#L8","missing":"记录未给出运行小时"}]}
```

计划指定情景时补 `scenario`。有数值时改用 `schema.add_parameters`。
