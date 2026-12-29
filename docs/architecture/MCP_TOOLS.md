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

## 共享参考材料和自主交接

内置两个节点的每个岗位均显式配置 `shared_notes: [read, write]`。可分别给读、写权限，个人角色省略时都不授予。只复用现有控制服务，不额外启动进程。名称只作显示标签，服务负责选择路径。共享内容按本次运行的节点归属存入项目工作区的 `tmp/<owner>/`，同一节点不按角色分目录。

- `shared_write(name,text)` 创建不可覆盖的文本记录。可传 CSV、JSON 或 Markdown 文本。另存改稿时换名称。单份上限 64,000 字符，单节点最多 64 份，包含封装合计不超过 4 MiB。
- `shared_read()` 列表分页，`shared_read(note_id=...)` 读取正文，分别按条数和字符数续读。使用返回的 `next_offset`，勿把预览当作全文。
- `send` 可附 `item_ids`，映射节点还可附 `receipt_ids`。控制服务验证已有行及当前运行回执。双方有共享读取权时可附 `note_ids`。不必先建行或中间表。超过 4,000 字符或回包过大时，若发送人可写且接收人可读，服务保存全文并传递预览和编号。超限、无权限或无效引用时本回合仍可改发短消息。
- 共享材料仅供协作。所有获准读取的岗位均可查看，只放允许共享的内容。受限资料仅传允许披露的引用。正式采用前回查原件或计算回执。临时文件不随成果回存，输入和回包可能留在本机日志，外发前检查。禁止执行脚本，禁止通过文件获取新权限。

### 权限、字段和计量核对

`check_access` 可辨识操作签名或唯一可见的简写。返回的 `resolved_as` 仅供核对。联系人名和未知操作分别返回 `contact_name`、`unknown_operation`。查询不会修改授权或调用工具。操作授权与资料绑定分开检查。执行工具仍用实际名称。

`inspect_schema(field="...")` 从当前 Schema 查找声明位置，列出条件分支和数组模板。对数组使用路径、`[]` 或 `[*]` 可预览新增项。修改已有项仍需明确位置。紧凑映射首次操作可自动取得主稿修订，不会跳过并发检查。替换已有内容、通用编辑、正式复核或交付前需显式读取主稿。

已有行按明确 ID 或唯一绑定的 `inventory_id` 定位。无行时可直接回交回执。单个候选用 `map_candidates(id,receipt,reason)`。选择时可用 `basis_field`、`scope_field` 指向回执内适当的短原文，长文本仍应准确摘录。引用是否支持采用由作者负责。省略数据库状态时，仅对当前状态未知且通过本轮供方和计入检查的可用行推断服务可用。活动库身份另核。无数据应保留查证位置和缺口。

工具核对可精确定位、紧跟读数的常见单位，未指明制式时保留原写法。明确的情景系数应以具名输入和出处另列。推算主量可通过其原始计算编号参与供方折算。预检和交付的可选 `mapping_warnings` 用于提示多个计入项复用直接读数或由该读数推算附带量的风险。是否重复、是否覆盖所需服务仍须结合计划与供方范围判断，不因共享定额自动排除。

`mapping_run_stats.py` 分记无权查询、名称异常、已知未授权工具的运行时拦截、工具结构化拒绝、共享操作、自动转存和引用交接。后续同回合交接按接收人匹配，不能据此推定行为动机。一次交接可同时符合两种观察，不能相加作为事件总数。
