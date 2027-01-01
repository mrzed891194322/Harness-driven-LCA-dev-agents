# 登记缺量参数

缺量参数用 `schema.add_missing_parameters`，填写 `basis`，省略 `exchange`。 `missing` 只照录原件中的标记或原话，解释另填可选的 `reason`。单独的横杠可以是缺量标记，负数和编号中的横杠不算。

```json
{"rows":[{"id":"M3","flow":"运行时长","process":"涂布","kind":"time","basis":"batch","ref":"S1#L8","missing":"记录未给出运行小时"}]}
```

计划指定情景时补 `scenario`。有数值时改用 `schema.add_parameters`。
