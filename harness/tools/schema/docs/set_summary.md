# 写入参考流与覆盖情况

非空清单用 `schema.set_summary` 填写参考流、覆盖情况和缺口。`coverage` 选 `complete` 或 `partial`。例如交付基准为 1 kg 产品、范围内仍有缺证时可传

```json
{"reference_flow":{"name":"Product","quantity":1,"unit":"kg"},"coverage":"partial","gaps":["缺当期电表读数"]}
```

`gaps` 无缺口时传 `[]`。`reference_flow.quantity` 须大于 0。计划指定情景时按当前工具定义补字段。先读主稿再写入。
