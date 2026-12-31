# 批量新增前景清单行

仅在 `schema.edit` 提供 `items` 时使用。先读主稿，一次仅传 `items`，每批 1 至 20 行。假设计划已给计量基准、未指定情景，原件 S1 第 3 行确有树脂投入 14 kg，可传

```json
{"items":[{"id":"R1","flow":"树脂","kind":"原料","process":"涂布","exchange":"external_input","ref":"S1#L3","value":14,"unit":"kg"}]}
```

用实际编号和出处替换示例。计划指定情景时补 `scenario`。缺量时用 `missing` 照录缺量原文，省略 `value`，不要填零。汇总行用 `map_as` 选择总量或分项，分项用 `parent_id` 指向直属汇总。

批中一行出错，整批不写入。核对报错行再提交。同一 ID 已有不同内容时，按 `item_id` 修订，勿换编号重复新增。
