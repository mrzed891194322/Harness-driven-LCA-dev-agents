# 登记工序与厂内交接

先读主稿，按原件逐个调用 `schema.edit` 登记工序。`final=true` 同时设置交付基准。

```json
{"process":{"id":"prep","product":"Intermediate","source":"S1","line":3,"value":3,"unit":"kg","final":false}}
```

```json
{"process":{"id":"finish","product":"Product","source":"S1","line":4,"value":2,"unit":"kg","final":true}}
```

若中间品全部转入下一道工序，另传

```json
{"transfer":{"id":"int","provider":"prep","process":"finish","source":"S1","line":3,"value":3,"unit":"kg"}}
```

生产方 `provider` 和接收方 `process` 须是两个已登记工序。重号时核对原稿。
