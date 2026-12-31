# 选择变量写法

`calculation.evaluate` 每次只用 `values` 或 `inputs` 中的一种。无量纲数可传 `{"expression":"a/b","values":{"a":3,"b":4},"unit":"1"}`。需要保留输入单位和来源时，改用 `inputs`。例如功率乘时长

```json
{"expression":"p*h","inputs":[{"name":"p","quantity":5,"unit":"kW","ref":"meter#L2"},{"name":"h","quantity":4,"unit":"h","ref":"shift#L3"}],"unit":"kWh"}
```

请替换为真实出处。变量名以英文字母开头，后续可用字母、数字和下划线。公式中出现的每个名字只定义一次。提示缺少变量时核对拼写和大小写，删去公式未用的变量。纯数字算式会忽略附带变量。
