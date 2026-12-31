# 删除未引用草稿行

删除未被其他行引用的草稿行用 `schema.remove_item`。只传主稿中的 `item_id`。

```json
{"item_id":"R1"}
```

仍被分项、推算输入或其他行引用时不能删除。先核对引用再提交。父版已有多来源的行须保留各条读数，改选用 `schema.correct_item` 的 `selected`。
