# 登记原件直接流

直接流用 `schema.add_flows`。只传 `rows`，每批 1 至 20 行，每行用原始读数和单位。假设计划已给计量基准、未指定情景，原件 S1 第 3 行确有树脂投入 14 kg，可传

```json
{"rows":[{"id":"R1","flow":"树脂","process":"涂布","kind":"material","exchange":"external_input","ref":"S1#L3","value":14,"unit":"kg"}]}
```

用实际编号和出处替换示例。`exchange` 按本工序边界选择，如 `external_input`、`external_output`。计划指定情景时补 `scenario`。缺量不要填零，改用 `schema.add_missing`。

获准换算时，若需统一单位，填可选的 `to_unit`。例如原文为 750 g，填 `"value":750,"unit":"g","to_unit":"kg"`。工具保留原读数和公式，采用 0.75 kg。跨量纲或改变计量基准时另列推算依据。
