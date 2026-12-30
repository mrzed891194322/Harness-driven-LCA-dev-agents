# 计算工具 calculation

这个独立的本地 stdio MCP 支持离线计算和同量纲换算。它对研究资料和工作稿只读。宿主可为本轮指定单独的计算回执目录，方便核对和连续计算。按岗位在 `agents/<id>.yaml` 中选用一项或两项操作。

```yaml
tools:
  calculation: [evaluate, convert]
```

## 按公式计算

调用 `evaluate` 只需公式和结果单位。以下示例均使用合成数据。

```json
{"expression": "12 / 3", "unit": "kg"}
```

变量可用 `values` 简写，每个变量的输入单位记为 `"1"`。需要记录具体单位、来源或前次计算时，改用 `inputs`。二者只选一种。

```json
{"expression": "a / b", "values": {"a": 12, "b": 3}, "unit": "1"}
```

例如，用功率和运行时长核算电量，按 1 kWh = 0.0036 GJ 换算。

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

返回的 `exact` 为 `"279/1250"`，`decimal` 为 `"0.2232"`，`quantity` 为 0.2232，`rounded_quantity` 为 0.22，`unit` 为 GJ。工具按输入的十进制数进行有理数运算，仅在显示时舍入。

- 基准缩放用 `amount * target / base`。先把目标和基准换成相同单位。
- 合计或差额用 `feed + makeup - product - loss`。先核对边界，避免把内部流或汇总行重复相加。
- `evaluate` 只计算表达式，调用方核对量纲和结果单位。变量名以英文字母开头，其余可用英文字母、数字和下划线，最多 96 个字符。允许十进制数、括号、空格和 `+ - * /`。不执行函数或代码。
- 含变量的公式只传实际参与计算的变量，每个传一次。纯数字公式若附带合规变量，工具仅计算式内数字并返回 `warning` 和空的 `inputs`。需要保留变量出处时，用变量名重新列式。

## 连续计算

每次成功调用都返回唯一的 `calculation_id` 和精确的分数或整数文本 `exact`。如果前景主稿中的 `energy-per-batch` 行已采用上例的计算结果，后续直接引用该行。

```json
{
  "expression": "energy * count",
  "inputs": [
    {"name": "energy", "item_id": "energy-per-batch"},
    {"name": "count", "quantity": 10000, "unit": "1"}
  ],
  "unit": "GJ"
}
```

工具按同一版主稿中 `known` 行的采用值计算。已采用回执时自动读取 `exact`，本例用 279/1250 算出 2232 GJ。返回的 `inputs` 保留行号，补齐数量、单位及适用的回执号。循环小数以 JSON 数字近似展示，后续始终按 `exact` 连算。`source_revision` 标记本次读取的主稿版本。变更来源行数量、单位或采用回执后，需重算受影响的结果。

没有清单行的中间步骤可用 `{"name":"energy","calculation_id":"上一步回执号"}`。前景主稿中已有行采用该回执时请用行号，工具不会按回执号猜行。

宿主通过环境变量 `LCA_CALC_DIR` 指定已建好的本轮可信目录，使用解析后的绝对路径。成功回执以 `<calculation_id>.json` 原子写入，文件内容与返回结果相同，禁止覆盖。工具不接受路径参数。独立运行未设置该变量时仍可计算，但不会存档，也无法引用旧回执。

## 同量纲换算

向 `convert` 传入原数量和单位。例如换算电量。

```json
{"quantity": 62, "from_unit": "kWh", "to_unit": "GJ", "ref": "s-meter#row1"}
```

返回 `quantity` 为 0.2232，附带换算公式、输入和回执 ID。前景主稿也可直接传 `{"item_id":"energy-per-batch","to_unit":"kWh"}`。未入稿的中间结果可用 `calculation_id` 和 `to_unit` 直接换算，保留原计算依据。单位符号区分大小写，以下每行可互换。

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

1. 原件读数另记在原文证据里。计算使用实际采用值，`ref` 可带完整资料 ID 和定位。引用同行读数用 `observation`，跨行用 `item_id`，同一输入只能选其一。只有明确采用的修正才替代原读数参与计算。
2. 在有回执读取权的前景写入岗位，整行提交时可在推算依据中提供 `calculation_id` 和出处，由编辑工具补齐结果、单位、公式及输入。手动填报须与回执完全一致。单独核对输入、公式和最终单位。工具不确认资料真实性。
3. `places` 只影响展示值 `rounded_quantity`，可指定 0 至 12 位小数，恰在两数中间时取末位为偶数的值。返回的 `decimal` 字符串保存指定舍入前的值，最多 34 位有效数字。清单数值字段使用 JSON 数字。
4. 表达式最多 512 个字符、32 个输入，另有语法树、数值大小和 16 KiB 回传限制。分母为零、超出范围或参数错误时，工具返回 `ok=false` 和提示，不能用零代替缺失结果。

在仓库根运行 `uv run --no-sync pytest -q src/tests/test_calculation.py`，可核对换算、公式、错误处理和实际 MCP 调用。
