# 登记缺量流

缺量流用 `schema.add_missing`。`missing` 照录说明缺量的原文，不填 `value` 或 `unit`，不要填零。

```json
{"rows":[{"id":"M1","flow":"溶剂","process":"涂布","kind":"material","exchange":"external_input","ref":"S1#L6","missing":"台账未给出当期用量"}]}
```

计划指定情景时补 `scenario`。有数值时改用 `schema.add_flows`。
