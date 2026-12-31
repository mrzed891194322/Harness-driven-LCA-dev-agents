# 为已登记行追加更正

更正已登记行用 `schema.correct_item`。原值保留，另存更正依据。`decision` 选 `proposed`、`adopted` 或 `rejected`。

```json
{"item_id":"R1","ref":"S1#L13","value":12,"reason":"原件勘误后的读数","decision":"adopted"}
```

`item_id` 取自主稿。只有 `adopted` 采用新值。不要换编号重复新增同一行。
