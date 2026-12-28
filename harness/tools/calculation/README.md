# 只读计算工具 calculation

这个独立的本地 stdio MCP 只使用调用参数计算，无需网络、密钥、文件或数据库。按岗位在 `node.yaml` 中选用一项或两项操作。

```yaml
tools: [calculation.evaluate, calculation.convert]
```

## 按公式计算

向 `evaluate` 传入公式、具名输入和结果单位。例如用功率和运行时长核算电量，按 1 kWh = 0.0036 GJ 换算。下例采用合成数据。

```json
{
  "expression": "power * hours * 0.0036",
  "inputs": [
    {"name": "power", "quantity": 15.5, "unit": "kW", "ref": "s-meter#p.2", "observation": "meter_power"},
    {"name": "hours", "quantity": 4, "unit": "h", "ref": "s-shift#row3"}
  ],
  "unit": "GJ",
  "places": 2
}
```

返回的 `decimal` 为 `"0.2232"`，`quantity` 为 0.22，`unit` 为 GJ。工具按输入的十进制数进行有理数运算，最后才舍入。中间结果建议不指定 `places`，多步运算尽可能合并为一个表达式。

- 基准缩放用 `amount * target / base`。先把目标和基准换成相同单位。
- 合计或差额用 `feed + makeup - product - loss`。先核对边界，避免把内部流或汇总行重复相加。
- `evaluate` 只计算表达式，变量单位与返回单位由调用方核对。变量名以英文字母开头，其余可用英文字母、数字和下划线，最多 32 个字符。每个变量必须提供一次，且必须参与计算。允许十进制数、括号、空格和 `+ - * /`。不执行函数、代码或路径操作。

## 同量纲换算

向 `convert` 传入原数量和单位。例如换算电量。

```json
{"quantity": 62, "from_unit": "kWh", "to_unit": "GJ", "ref": "s-meter#row1"}
```

返回 `quantity` 为 0.2232，附带换算公式和输入。单位符号区分大小写，以下每行可互换。

| 量 | 支持的符号 |
|---|---|
| 质量 | µg、μg、ug、mg、g、kg、t |
| 体积 | mL、L、m3、m³ |
| 能量 | J、kJ、MJ、GJ、Wh、kWh、MWh |
| 功率 | W、kW、MW |
| 时间 | s、min、h、d |
| 物质的量 | mmol、mol、kmol |
| 长度 | mm、cm、m、km |
| 比例 | 1、% |

跨量纲、未支持的单位会被拒绝。由质量算体积需要密度，由功率算能量需要时长。先取得有依据的参数，再用 `evaluate` 列式。

## 写入前景清单

1. 原件读数另记在原文证据里。计算使用实际采用值，`ref` 可带完整资料 ID 和定位，`observation` 可指向本行对应的原件字段。只有明确采用的修正才替代原读数参与计算。
2. 把 `quantity` 和 `unit` 写入清单行，保留 `inputs` 和 `formula` 作为推算依据，同时补齐相应的资料引用。单独核对输入、公式和最终单位。工具不写入工作稿，也不确认资料真实性。
3. `places` 可指定 0 至 12 位小数，恰在两数中间时取末位为偶数的值。返回的 `decimal` 字符串保存指定舍入前的值，最多 34 位有效数字。清单数值字段使用 JSON 数字。
4. 表达式最多 512 个字符、32 个输入，另有语法树、数值大小和 16 KiB 回传限制。分母为零、超出范围或参数错误时，工具返回 `ok=false` 和提示，不能用零代替缺失结果。

在仓库根运行 `uv run --no-sync pytest -q src/tests/test_calculation.py`，可核对换算、公式、错误处理和实际 MCP 调用。
