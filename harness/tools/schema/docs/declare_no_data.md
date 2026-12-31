# 声明无可用资料

确无可用行时用 `schema.declare_no_data`，保留空清单。当前稿须为空。`evidence` 和 `gaps` 都至少一条，照录出处和缺口说明。

```json
{"evidence":["S1#L1"],"gaps":["原件无可用读数"]}
```

有可用行时不要走这条路径，改用对应窄动作登记后再 `schema.set_summary`。
