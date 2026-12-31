# 登记其他基准原始流

未折算到交付基准的台账流用 `schema.add_observations`。每行须填 `basis` 和带方向的 `exchange`。例如按日记录的用水

```json
{"rows":[{"id":"W1","flow":"水","process":"清洗","kind":"water","basis":"day","exchange":"external_input","ref":"S1#L4","value":4,"unit":"kg/d"}]}
```

`basis` 写原件计量基准。计划指定情景时补 `scenario`。缺量改用 `schema.add_missing_observations`。
