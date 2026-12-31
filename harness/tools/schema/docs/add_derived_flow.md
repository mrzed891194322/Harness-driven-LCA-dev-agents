# 登记手工推算流

手工推算流用 `schema.add_derived_flow`。写入 `formula`、`inputs`、计算结果 `quantity` 和 `unit`，不带 `calculation_id`。例如两段用量相加

```json
{"id":"D1","flow":"蒸汽","process":"锅炉","kind":"energy","exchange":"external_input","quantity":8,"unit":"kg","ref":"S1#L6","formula":"a+b","inputs":[{"name":"a","quantity":3,"unit":"kg","ref":"S1#L6"},{"name":"b","quantity":5,"unit":"kg","ref":"S1#L7"}]}
```

`inputs` 每项给 `name`、`quantity`、`unit`，可附 `ref`。跨行引用已登记行时改传 `item_id`。计划指定情景时补 `scenario`。

每个输入变量都须在公式里使用。输入的 `ref` 可直接写 `S1#L3`，工具保存完整资料编号。
