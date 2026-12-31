# 按编号读取本轮回执

仅当 `schema.read` 提供回执参数时使用。将示例编号替换为本轮实际返回的完整编号。核对公式、输入和结果时，按计算回执编号读取。

```json
{"calculation_id":"calc_0123456789abcdef01234567"}
```

核对供方时，单独传 `{"provider_receipt_id":"provider_0123456789abcdef01234567"}`。短回执分别见 `calculation` 或 `provider`。

每次只传一种编号，分页时沿用该编号并将 `next_offset` 填入 `offset`，可另设 `limit`。若找不到回执，核对前缀和所属轮次。不要用供方实体 ID 或系统求解回执编号代替。
