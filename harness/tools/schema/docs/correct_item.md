# 保留原值，追加来源或改选

`schema.correct_item` 处理同一条目、同一基准和单位的原件数值。先登记一条原始读数。其他基准先用观测和换算处理。

追加第二个来源并采用新值。只登记、保留原选择用 `candidate`，采用新值用 `select`，暂不选用任何值用 `pending`。

```json
{"item_id":"R1","ref":"S2#L3","value":12,"reason":"以现场称量为准","decision":"select"}
```

工具返回新增的 `evidence_id` 和当前 `selected`。原值为 E1，后续读数在本行依次编号。改选只传已有编号，不用重抄数量和出处。用户在修订意见里点选编号后须照此选用，宿主核实决定来源。

```json
{"item_id":"R1","selected":"E1","reason":"用户指定采用首份台账"}
```

证据不足可传 `selected:null`，再用 `set_summary` 登记 partial 和缺口。已有其他行引用该数量时，先核对引用行，避免沿用过时的计算输入。

原件勘误沿用 `proposed`、`adopted` 或 `rejected`，仅 `adopted` 采用新值。每次勘误保留原件与理由。

```json
{"item_id":"R1","ref":"S1#L13","value":12,"reason":"原件勘误后的读数","decision":"adopted"}
```
