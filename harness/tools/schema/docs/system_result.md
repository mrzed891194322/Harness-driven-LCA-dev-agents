# 采用系统求解结果

读稿后核对本轮完整求解回执。例为仅分析贡献，用 `schema.edit` 选一项。按实际替换编号、目标和说明。

```json
{"system_result":{"system_receipt_id":"system_0123456789abcdef01234567","coverage":"complete","upstream":["S1#p2"],"targets":[{"impact_id":"tox"}],"conclusions":["抵扣超过生产过程的正贡献"],"limitations":["仅限厂界"]}}
```

分析双向重算情景还需 `parameter_unit` 和 `held_fixed`。系统清单稿必填 `targets`、`evidence`、`provenance`，去掉分析专用字段。选环境流用 `flow_id` 和 `direction`，匹配多行时补 `location_id`。

缺项传 `coverage="partial"` 并列出 `gaps`。确认替换原结果和说明才加 `replace=true`。
