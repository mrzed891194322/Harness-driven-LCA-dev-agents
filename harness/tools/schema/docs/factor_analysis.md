# 按活动量与因子估算

先读稿，按原件用 `schema.edit` 整稿写入。例为用量减少 12%。

```json
{"factor_analysis":{"method":"因子法","unit":"kg CO2e","items":[{"id":"W37","activity":36,"unit":"L","factor":7,"factor_unit":"kg CO2e/L","ref":"S1#L1"}],"excluded":[],"scenarios":[{"id":"a","changed_id":"W37","changed_field":"activity","change_pct":-12,"ref":"S1#L2"}]}}
```

分开引用时把 `ref` 换成 `activity_ref` 和 `factor_ref`，先对齐单位。缺项按 `id`、`reason`、`ref` 列入 `excluded`。情景只改一项，`after` 和 `change_pct` 二选一。确认覆盖才传 `replace=true`。已用求解回执则不能改用估算。
