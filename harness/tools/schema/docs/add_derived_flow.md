# 登记手工推算流

手工推算流用 `schema.add_derived_flow`。填 `formula`、`inputs` 和结果单位 `unit`。已有本轮结果回执时用 `schema.adopt_calculated_flow`。例如两段用量相加

```json
{"id":"D1","flow":"蒸汽","process":"锅炉","kind":"energy","exchange":"external_input","quantity":8,"unit":"kg","ref":"S1#L6","formula":"a+b","inputs":[{"name":"a","quantity":3,"unit":"kg","ref":"S1#L6"},{"name":"b","quantity":5,"unit":"kg","ref":"S1#L7"}]}
```

计划指定情景时补 `scenario`。

结果 `quantity` 可省略，由工具按公式计算。每个输入变量都须入式。已有行只填 `name` 和 `item_id`，未入稿的中间回执填 `name` 和本轮有权读取的 `calculation_id`。直接输入给 `name`、`quantity`、`unit`，原件定位可写 `S1#L3`。每个输入都已注明依据时，推算行本身可省略 `ref`。

若两段用量已登记为 F1 和 F2，可直接按编号求和。需要将结果作为两行的汇总时，用 `schema.group_items` 指定这三行的编号。

```json
{"id":"D2","flow":"蒸汽","process":"锅炉","kind":"energy","exchange":"external_input","unit":"kg","formula":"a+b","inputs":[{"name":"a","item_id":"F1"},{"name":"b","item_id":"F2"}]}
```
