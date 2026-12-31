# 按公式计算

`calculation.evaluate` 必填 `expression` 和结果 `unit`。例如将每批 18 kg 的用量平分给 4 件产品

```json
{"expression":"18 / 4","unit":"kg/件"}
```

结果为每件 4.5 kg。公式只含十进制数、变量、括号及 `+ - * /`，单位写在公式外。工具按给出的数字运算，需先核对量纲、倍率和基准。涉及原件依据时，用具名变量保留来源。

分母为零时核查输入，缺失的数量不能按零计算。公式过长可拆成多步。成功后用 `quantity` 核对结果，同轮继续计算可引用 `calculation_id`。`places` 只控制 `rounded_quantity` 的显示精度。
