# 角色如何获得操作

## 控制服务

`src/backend/lca/control.py` 按角色生成 `harness_control` 的操作和参数约束。项目 ID、节点、身份、主文件和最近读取的修订由服务绑定。模型不能通过工具参数改写这些权限。

| 操作 | 用途 |
|---|---|
| `read()` | 读取主文件。用 `source` 读取本轮非 PDF 资料，用 `input` 读取已绑定的只读输入。 |
| `inspect_schema()`、`validate()` | 查看类型或主动预检。预检没有正式接收效力。 |
| `edit(changes)` | 授权写者执行 JSON Patch 的 add、replace、remove。空路径允许替换整份 JSON 对象。 |
| `review(verdict, note, item_ids?)` | 仅授权复核者可以登记意见，绑定最近读取的主稿修订。 |
| `send(to, message)` | 联系许可范围内的同事。成功后结束本回合。 |
| `pause(reason)` | 描述缺项并等待补料。再次启动时沿用已回存的稿件。 |
| `deliver()` | 仅本节点交卷人可以发起。拒收后当前角色可以自行修正、联系他人或请求补充。 |

## 读取大清单

小稿件以 `data` 返回。大稿件改为 JSON 字符串分页。用 `read(index=true)` 查行 ID，再用 `read(item_ids=["I1"])` 取条目。已绑定输入可在相同调用中加 `input="inventory"`。清单索引和指定行也可能需要续读。

保留读取参数，按返回的 `next_offset` 续读并拼接 `text`，直到 `has_more=false`。偏移量按 Unicode 字符计算，序列化后每次回复最多 16 KiB。主稿续读时传回首段的 `revision`，稿件变化后从头重读。无需访问临时路径。

## 业务服务

[file_reader](../../harness/tools/file_reader/README.md) 只有在角色的 `tools` 明确列出操作时才启用。用本轮短编号或完整 ID 请求 PDF。授权由宿主传入，文件路径不进入工具参数。调用 `pdf_render` 时可以用 `region=[左,上,右,下]` 放大子图，坐标相对可见整页从 0 到 1。按返回的 `region_ref` 引用原页位置，仍需核查表格重复和图内数字。

`pi.business_bindings` 只接入按名称获准的只读操作。内置映射的检索角色可以检查 openLCA 连接、查询候选及供应关系、批量核对已知过程与流的组合，并通过 `inspect_provider` 获取定量参考与边界证据。前景清单默认不需要数据库。

仅授权该操作的进程收到 `HARNESS_PROVIDER_DIR`。成功配对后，工具创建不可覆盖的本轮回执。映射节点的同事可用 `read(provider_receipt_id=...)` 读取该证据，支持按偏移量续读，不授予数据库访问权或文件路径。换轮、续跑后重新查证。授权库原文留在本机，参见[背景映射交付](ARTIFACTS.md#背景映射交付)。

工具包可用 MCP 封装已安装的 CLI 并提供方法说明。注册了服务并不代表每个角色都能使用它。准确配置 `server.operation` 并核查实际实现。见[个人 MCP 示例](../../.agents/skills/harness-edit/references/tools.md)。

## 计算服务

[calculation](../../harness/tools/calculation/README.md) 对资料和工作稿只读。默认供前景清单三个岗位、映射编辑者与复核员使用。两项操作可以独立授权。

- `evaluate` 只要求 `expression` 和结果 `unit`。纯数字直接列式。具名变量可用 `values` 字典简写，输入单位默认 `"1"`。需要单位、来源或前次结果时改用 `inputs` 数组，不能同时传两者。
- `convert` 要求 `quantity`、`from_unit`、`to_unit`，仅换算同量纲单位。可附 `ref`、`observation` 或 `item_id`。

成功调用返回 `calculation_id`，`exact` 保存精确分数或整数。`places` 仅舍入返回的 `quantity`。例如计算 `20 / 3` 时指定 `places=1`，得到 6.7。下一步 `evaluate` 的 `inputs` 用 `name` 和上一步的 `calculation_id` 引用 20/3，再乘 3 得 20。若引用清单行，再附 `item_id`。

宿主只向计算服务注入本轮回执目录 `LCA_CALC_DIR`。工具将成功结果保存为 `<calculation_id>.json`。调用仅表示试算，清单通过显式 ID 采用结果。详见[计算回执与归档](ARTIFACTS.md#计算回执)。

## 按对象填写与映射工具

先用 `read()` 取得主稿修订。只读输入或原件不传修订号。冲突时重新读取主稿，当前回合授权和交卷权保持不变。

| 操作 | 用法 |
|---|---|
| `inspect_schema(path, values?)` | 按 JSON Pointer 或点分路径（如 `data.items[0]`、`data.items[]`）查看当前对象可填写字段、必填项和缺项。空路径查根，末尾 `/-` 查待追加行。试填值只用于查看条件约束。无路径仍返回完整 Schema。 |
| `edit(path, fields)` | 填写指定的对象字段，保留未提交的值。完整检查用 `validate()`。复杂结构及删除仍可单独用 `edit(changes)`。 |
| `check_access(operation)` | 返回 `allowed` 与能协助的直接联系人。可查控制操作、业务操作及完整 MCP 名。查询不授予权限。 |
| `map_record` | 从绑定的清单或原件建立一行。根据输入类型仅显示相应参数。 |
| `map_candidates` | 为已有行补充候选与真实供方回执。没有行也可直接通过消息提供回执编号。 |
| `map_select` | 选择候选或直接提交本轮供方回执。可自动处理同口径的兼容单位。 |
| `map_defer` | 保留观察量及候选，说明暂缓、排除或未匹配的原因。 |
| `map_item` | 原有自定义作者默认保留组合入口。内置映射角色只看获准的简化操作。 |
| `map_summary` | 由作者确认缺口、交付基准与查库状态。根据行决定及缺口整理完成情况。无数据须显式声明并提交证据。 |

### 从已有原件到供方量

下列参数仅示范工具调用。实际 ID、单元格和判断取自本次原件及计划。

1. 直接使用表格可调用 `map_record(id="a", flow="辅料", observations=[{"source":"S1","cell":"领用!B3","unit":"kg"}], reason="待查供方")`。纯文本用 `quote` 加 `value` 与 `unit`，重句另给 `line`。仅为背景信息的观察需写 `field`。已绑定清单则传 `inventory_id`，不抄量、单位、名称。
2. 主量经计算得到时传 `calculation_id` 并附关键原始观察。供方折算另传 `conversion_id`。使用计算工具返回的本次编号，原量、单位和公式由宿主绑定。
3. 检索员可对已有行提交 `map_candidates(id="a", alternatives=[{"receipt":"本轮回执编号","reason":"适用性待核"}])`。选择时调用 `map_select`，传同一行 ID、`state`、`receipt`、`reason`、`basis_quote`、`boundary` 和 `fulfillment`。用 reason 一并说明口径和边界。按需再传覆盖引文、相关行、运输复核和折算回执。工具带入供方信息，未证实的决定会暂缓或被拒。更换来源或已选项须 `replace=true`。无足够依据可用 `hold=true` 或只保留候选。
4. 用 `map_summary(database_status="available", gaps=[])` 举例，仅在确认可用且缺口已解决时传这组值。缺口非空时记为部分交付。无可用数据用 `no_data=true` 加 `evidence` 和 `gaps`。用 `validate()` 复查再由授权人 `deliver()`。复杂输入可直接按交付定义写稿，全部入口共用同一最终检查。

任意角色均不能凭调用这些操作扩大文件或数据库权限。字段查询和写入支持常用对象定义和条件，复杂组合以完整校验为准。参见[版本和计入规则](ARTIFACTS.md#核对服务是否齐全)。

### 操作权限和证据

`check_access(operation="calculation.convert")` 可在执行前只读查询。看 `allowed` 判断授权，`ok` 只表示查询成功。控制服务直接拒绝越权操作并提供有该权限的直接联系人。Pi 也会对未注册的 MCP 调用给出提示，保留原始审计事件。联系人来自该次冻结配置。缺少合法联系人时请核对操作名或说明阻碍。不能借查询执行其他人的操作。

同口径、不同单位且未给折算回执时，`map_select` 按本角色换算权限调用统一换算实现，回传 `auto_conversion`。工具只接受支持且量纲兼容的单位。密度、浓度、配比、货运或计量定义的差异由作者明确计算并传 `conversion_id`。可用 `read(calculation_id=...)` 复核本次回执。缺证时可以仅保存候选。省略 gaps 时汇总会依据未决行原因补充缺口，不清空已记录的缺口。
