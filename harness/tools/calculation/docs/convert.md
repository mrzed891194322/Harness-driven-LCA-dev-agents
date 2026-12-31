# 换算同量纲单位

调用 `calculation.convert` 时给出数量、原单位和目标单位。例如将 2.5 kWh 换成 MJ

```json
{"quantity":2.5,"from_unit":"kWh","to_unit":"MJ"}
```

返回 `quantity` 为 9，`unit` 为 MJ。也可直接传本轮的 `calculation_id` 和 `to_unit`，沿用原计算的精确值。已绑定前景主稿且支持按行取值时，可传 `item_id` 和 `to_unit`。

单位须按工具列出的拼写填写，注意大小写。遇到跨量纲错误，核实原单位和换算依据。例如体积换质量需要密度，缺少依据时应保留缺口，不能直接将 L 改成 kg。
