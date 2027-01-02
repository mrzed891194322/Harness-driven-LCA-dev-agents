# 角色如何获得操作

## 三个研究节点使用同一套名称

节点配置、岗位提示和工作区预览都按用途显示 `分组.操作`。Pi 在 MCP 协议中使用 `mcp__分组__操作`。不要授权整个工具组。工具未挂载时，提示词、交接或重连都不能增加操作权限。

| 工具组 | 使用方式 | 权限边界 |
|---|---|---|
| `reader` 读取原件 | `read(source="S1")` 自动判断文本、表格、Office 和 PDF。PDF 分页、检索、看图都在这里 | 只读本次绑定副本。PDF 另需 `pdf` 授权，图片需要模型支持 |
| `schema` 主稿与证据 | `read()` 读主稿，按回执编号读证据。`inspect` 查字段，`edit` 填稿，`validate` 预检 | `receipt` 只增加回执读取权。主稿修订与角色绑定。预检不会交卷 |
| `mapping` 映射判断 | `record` 登记用量，`candidates` 补备选，`select` 选择，`defer` 暂缓，`summary` 管理人工缺口 | 操作当前稿，不修改数据库。候选登记不等于选定 |
| `openlca` 数据库和求解 | `query_descriptors` 查找，`inspect_provider` 核实供方，`build_model` 实建并计算，系统分析用 `inspect_system`、`solve_system` 等 | 逐项授权。写库必须有已确认的本机工作副本和完整证据。中断后先查记录 |
| `calculation` 数值计算 | `evaluate` 算式，`convert` 同量纲换算 | 签发本轮计算回执，不代替专业判断 |
| `workflow` 运行控制 | `help` 查操作手册，`shared_write`、`shared_read` 共享临时材料，`send` 交接，`review` 复核，`pause` 暂停，`deliver` 交卷 | 只联系本岗位获准的成员，复核对应实读修订，只有交卷人可正式提交 |

按需挂载。例如一名只读复核员可用以下配置。

```yaml
tools:
  reader: [read, pdf]
  schema: [read, receipt, inspect, validate]
  workflow: [help, review, send, pause]
```

`pdf` 和 `receipt` 是授权项，不新增同名调用。未选原件时不挂载阅读器。没有 PDF 时不向模型展示页码等选项。主稿不接收原件参数。原件引用使用正式编号，快捷输入可传短编号，实际写入时展开。

## 按需查手册

在岗位的 `tools.workflow` 中加 `help`。启动时只提供调用说明和本岗位可查的工具组。Agent 可以直接查某一页，也可以先查目录。

| 调用 | 返回内容 |
|---|---|
| `workflow.help(tool="schema")` | `topics` 列出可见主题及标题。上面的复核员可见 read、receipt、inspect、validate |
| `workflow.help(tool="schema", topic="batch_edit")` | 仅当本轮实际提供 `schema.edit` 且带 `items` 时，`text` 返回[批量新增示例](../../../harness/tools/schema/docs/batch_edit.md) |
| `workflow.help(tool="schema", topic="add_flows")` | 前景清单编辑岗按窄动作查阅，例如[登记直接流](../../../harness/tools/schema/docs/add_flows.md)。该岗看不到 `edit`、`batch_edit` 以及讲解 `schema.edit` 的页面 |
| `workflow.help(tool="calculation", topic="variables")` | 有 `calculation.evaluate` 权限时可读[变量示例](../../../harness/tools/calculation/docs/variables.md)。只挂载 convert 时只能读换算说明 |

查询不会读取主稿、取得修订号、执行示例或结束回合。校验有缺项、编辑参数混用、窄动作参数不符、公式缺少变量等情况可返回 `help` 引用。窄动作失败时引用指向该动作自己的主题。工具报错时 Pi 在简短原因后给出对应的查询写法。是否查阅和如何纠正由 Agent 决定。未授权的查询只提示“当前角色无权限。”。

第一版覆盖 Schema Editor 和 Calculation。[主题索引](../../../src/backend/lca/tool_help.py)按角色实际拿到的工具描述过滤，不以配置里是否登记过 `edit` 为准。新增主题时，在对应工具的 `docs/` 放入 UTF-8 Markdown，在索引中声明权限条件并补测试。每页至多 8 KiB，较长的说明按任务拆页。查询只接受已登记的工具和主题，不支持路径、符号链接或任意目录扫描。

## 常用操作

- `schema.inspect(field="字段名")` 查定义。顶层改动只传 `fields`，已有条目传 `item_id` 与要改的 `fields`，删除只传 `remove_id`。编号取自主稿，不能拿名称、数组下标或原件编号代替。
- `schema.edit(items=[…])` 一次新增最多 20 行。每行给 id、flow、process、kind。普通流给带方向的 exchange，如 external_input。沿用计划基准时可省 basis。分项加 parent_id，汇总加 map_as，小计同时给两者。参数和其他基准的读数要写明 basis。原有 direction 和 exchange 双字段写法保留。
- 原文读数给 ref、value、unit。缺量用 missing 保留缺证原文，不给 value。更正时在原行附 correction，给 ref、value、reason、decision，只有 adopted 采用新值。推算量给本轮 calculation_id，需读回执权限。文本行、工作表单元格、Word 或 PPT 段落核对原始值。PDF 和复杂证据仍可用 `path="data.items[]"` 与完整 fields。
- 建模用 `schema.edit(process=…)` 或 `schema.edit(transfer=…)`。查库用 `openlca.inspect_provider(process_id=…)`，工具查唯一的定量参考。另传 flow_id 时必须一致。角色判断供方用途和适用边界，同单位直接匹配可引用未截断的参考流名，覆盖范围仍需独立依据。计划明确限制所有供方时，可设置 provider_name_prefix 和 provider_location。留空时由研究者核对适用性。
- `mapping.record` 可单行或传 rows 批量登记。未给 choice 时各行分别填 reason。拥有选择权且同一供方、单位与边界判断适用时可附 choice 一并选择。不同判断分开登记。幂等重放不会重复写入。具备汇总权限时自动更新行缺口，人工缺口单独保留。最终工序已有交付基准时，汇总省略 reference_flow。核稿后用 `openlca.build_model()` 进行回读和基准求解。
- 分析时用 `schema.edit(factor_analysis=…)` 从直接因子推算贡献和独立情景，或用 `schema.edit(system_result=…)` 采用本轮实际求解回执。缺项保留原因。引用其他项目的结果时按普通资料处理。
- 错误先指出字段或缺口，返回可采取的动作。拒权只显示“当前角色无权限。”。不追加自动派工、无依据的代选或写库重试。

## 服务与兼容

`src/backend/lca/tool_groups.py` 将岗位配置编译为原有的细粒度授权。共享控制进程继续持有主稿修订、交接与提交状态。统一原件阅读由 file_reader 执行，openLCA 查询和求解由 control_openlca 执行。建模写入仍由控制进程绑定当前稿和本机授权，不能通过参数选择目录或冒用身份。个人 MCP 沿用服务名。旧配置与冻结会话继续识别原名，同一岗位不混用两种写法。

下文保留底层服务与历史参数名，供维护旧项目和核查回执。当前岗位示例见[建模编辑者](../../../harness/nodes/model/agents/editor.yaml)。

## 读取大清单

`schema.read()` 读主稿，`reader.read(source="S1")` 读取所选原件。两者分开调用。已导出的清单也作为原件读取。

小稿件以 `data` 返回。大稿件改为 JSON 字符串分页。用 `read(index=true)` 查行 ID，再用 `read(item_ids=["I1"])` 取条目。清单索引和指定行也可能需要续读。

保留读取参数，按返回的 `next_offset` 续读并拼接 `text`，直到 `has_more=false`。偏移量按 Unicode 字符计算，序列化后每次回复最多 16 KiB。主稿续读时传回首段的 `revision`，稿件变化后从头重读。无需访问临时路径。

## 业务服务

[file_reader](../../../harness/tools/file_reader/README.md) 只有在角色的 `tools` 明确列出操作时才启用。用本轮短编号或完整 ID 请求 PDF。授权由宿主传入，文件路径不进入工具参数。调用 `pdf_render` 时可以用 `region=[左,上,右,下]` 放大子图，坐标相对可见整页从 0 到 1。按返回的 `region_ref` 引用原页位置，仍需核查表格重复和图内数字。

`pi.business_bindings` 只接入按名称获准的只读操作。内置映射的检索角色可以检查 openLCA 连接、查询候选及供应关系、批量核对已知过程与流的组合，并通过 `inspect_provider` 获取定量参考与边界证据。前景清单默认不需要数据库。

仅授权该操作的进程收到 `HARNESS_PROVIDER_DIR`。成功配对后，工具创建不可覆盖的本轮回执。映射节点的同事可用 `read(provider_receipt_id=...)` 读取该证据，支持按偏移量续读，不授予数据库访问权或文件路径。换轮、续跑后重新查证。授权库原文留在本机，参见[背景映射交付](ARTIFACTS.md#背景映射交付)。

工具包可用 MCP 封装已安装的 CLI 并提供方法说明。注册了服务并不代表每个角色都能使用它。准确配置 `server.operation` 并核查实际实现。见[个人 MCP 示例](../../../.agents/skills/harness-edit/references/tools.md)。

## 计算服务

[calculation](../../../harness/tools/calculation/README.md) 对资料和工作稿只读。默认供前景清单三个岗位、映射编辑者与复核员使用。两项操作可以独立授权。

- `evaluate` 只要求 `expression` 和结果 `unit`。纯数字直接列式。具名变量可用 `values` 字典简写，输入单位默认 `"1"`。需要单位、来源或前次结果时改用 `inputs` 数组，不能同时传两者。
- `convert` 限同量纲，传 `quantity`、`from_unit`、`to_unit`，也可传前景工作稿的 `item_id` 与 `to_unit`。未入稿的中间结果可用 `calculation_id` 和 `to_unit` 直接换算，保留原计算依据。

成功调用返回 `calculation_id`，`exact` 保存精确分数或整数。`quantity` 使用未按小数位舍入的数值，`places` 仅生成 `rounded_quantity`。例如计算 `20 / 3` 时指定 `places=1`，展示值为 6.7。下一步 `evaluate` 的 `inputs` 用 `name` 和上一步的 `calculation_id` 引用 20/3，再乘 3 得 20。这是未写入清单的中间结果。前景跨行只传 `inputs=[{"name":"x","item_id":"I1"}]`，工具从同一版工作稿读取采用值并关联适用回执。

宿主提供本轮回执目录 `LCA_CALC_DIR`。前景工作区另以 `LCA_CALC_DRAFT` 绑定当前任务，Agent 不能指定项目、文件路径或修订号。工具将成功结果保存为 `<calculation_id>.json`。调用仅表示试算，清单通过显式 ID 采用结果。详见[计算回执与归档](ARTIFACTS.md#计算回执)。

## Schema Editor 与映射工具

Schema Editor 对外使用 `schema.read`、`schema.inspect`、`schema.edit` 和 `schema.validate`。下表沿用服务内部操作名。权限逐项授予，只读岗位没有编辑权。

先用 `read()` 取得主稿修订。只读输入或原件不传修订号。冲突时重新读取主稿，当前回合授权和交卷权保持不变。

| 操作 | 用法 |
|---|---|
| `inspect_schema(path, values?)` | 按 JSON Pointer 或点分路径（如 `data.items[0]`、`data.items[]`）查看当前对象可填写字段、必填项和缺项。空路径查根，末尾 `/-` 查待追加行。试填值只用于查看条件约束。无路径仍返回完整 Schema。 |
| `edit(fields, path?)` | 默认修改顶层。path 用于指定子对象，保留未提供的字段。 |
| `edit(item_id, fields)` | 按当前 Schema 的 x-lca-index 和 x-lca-id 找唯一行。如有 path，相对于该行。 |
| `edit(remove_id)` | 仅删除指定的索引行。已有引用仍需核对。 |
| `edit(changes)` | 高级 JSON Patch。加 item_id 时，所有路径相对该行。分组工具禁止以数字下标单独改删索引行，禁止整表覆盖。 |
| `map_record` | 从绑定的清单或原件建立一行。根据输入类型仅显示相应参数。 |
| `map_candidates` | 为已有行补充候选与真实供方回执。没有行也可直接通过消息提供回执编号。 |
| `map_select` | 用本轮回执直接选定供方并登记候选，工具用 `reason` 同时填写计量和边界理由。可自动处理同口径的兼容单位。 |
| `map_defer` | 保留观察量及候选，说明暂缓、排除或未匹配的原因。 |
| `map_item` | 原有自定义作者默认保留组合入口。内置映射角色只看获准的简化操作。 |
| `map_summary` | 由作者确认缺口、交付基准与查库状态。根据行决定及缺口整理完成情况。无数据须显式声明并提交证据。 |

### 在 model@1 登记文本原件

先用 `schema.read({})` 核对主稿和计划，按实际编号用 `reader.read({"source":"S1"})` 读文本。原件读取不授予主稿修订号。分页的 `limit` 按字符计。取得修订号只代表成功访问该版本。

- `edit(process=...)` 填 id、product、source、line、value、unit、final。工具绑定原件行号，为最终工序同步登记交付基准。厂内交接用 `edit(transfer=...)`，填 id、provider、process、source、line、value、unit。provider 是生产工序，process 是接收工序。移除误录的工序或连接时，在 changes 中单独提交 remove，path 指向该行，value 只给原行 id。
- 外购品或送处理项用 `map_record` 填 id、flow、process、source、line、value、unit、reason。缺量时用 `unknown=true` 代替 value 和 unit。表格、多条观察或换算保留 observations 写法。直接环境流不挂供方。
- `query_descriptors` 用 search 检索名称，可按 location 精确筛选地区。默认至多六项。按实际返回的 next_offset 续查，切换筛选条件时从头查。核实参考流、地区和边界后取得本轮回执。同单位、同交换类型且适用同一判断时，可给 `map_select` 传 ids 代替单个 id。每行独立校验，全部通过才保存。
- 用 `map_summary()` 汇总，缺证传 gaps。回执可证明查询服务可用，库名和工作副本仍须独立核对。保留缺口时交付部分成果。完整建模前重读主稿，检查各工序本批用量、内部连接和重复项，再调用 `build_model()`。写入异常须核对创建记录。

### 从已有原件到供方量

下列参数仅示范工具调用。实际 ID、单元格和判断取自本次原件及计划。

1. 直接使用表格可调用 `map_record(id="a", flow="辅料", observations=[{"source":"S1","cell":"领用!B3","unit":"kg"}], reason="待查供方")`。纯文本用 `quote` 加 `value` 与 `unit`，重句另给 `line`。仅为背景信息的观察需写 `field`。
2. 主量经计算得到时传 `calculation_id` 并附关键原始观察。供方折算另传 `conversion_id`。使用计算工具返回的本次编号，原量、单位和公式由宿主绑定。
3. 检索员可对已有行提交 `map_candidates(id="a", alternatives=[{"receipt":"本轮回执编号","reason":"适用性待核"}])`。选择时调用 `map_select`，传同一行 ID、`state`、`receipt`、`reason`、`basis_quote`、`boundary` 和 `fulfillment`。用 reason 一并说明口径和边界。按需再传覆盖引文、相关行、运输复核和折算回执。工具带入供方信息，未证实的决定会暂缓或被拒。更换来源或已选项须 `replace=true`。无足够依据可用 `hold=true` 或只保留候选。
4. 用 `map_summary(database_status="available", gaps=[])` 举例，仅在确认可用且缺口已解决时传这组值。缺口非空时记为部分交付。无可用数据用 `no_data=true` 加 `evidence` 和 `gaps`。用 `validate()` 复查再由授权人 `deliver()`。复杂输入可直接按交付定义写稿，全部入口共用同一最终检查。

任意角色均不能凭调用这些操作扩大文件或数据库权限。字段查询和写入支持常用对象定义和条件，复杂组合以完整校验为准。参见[版本和计入规则](ARTIFACTS.md#核对服务是否齐全)。

### 操作权限和证据

运行时只检查当前授权。未授权调用向 Agent 显示“当前角色无权限。”操作不执行，回合不切换。公共提示说明如何请求协助。联系人范围来自当前节点，Agent 决定是否联系以及联系谁。工具不猜操作名或推荐接手人。业务授权与本次资料的读取范围分别核对。

同口径、不同单位且未给折算回执时，`map_select` 按本角色换算权限调用统一换算实现，回传 `auto_conversion`。工具只接受支持且量纲兼容的单位。质量与距离相乘的常用写法如 `t·km`、`tkm`、`t*km` 可互认，制式不明的 `tons` 不作猜测。密度、浓度、配比、货运或计量定义的差异由作者明确计算并传 `conversion_id`。可用 `read(calculation_id=...)` 复核本次回执。缺证时可以仅保存候选。省略 gaps 时汇总会依据未决行原因补充缺口，不清空已记录的缺口。

## 共享参考材料和自主交接

内置示例挂载 `shared_read` 和 `shared_write`。可分别给读、写权限，个人角色省略时都不授予。只复用现有控制服务，不额外启动进程。名称只作显示标签，服务负责选择路径。共享内容按本次运行的节点归属存入项目工作区的 `tmp/<owner>/`，同一节点不按角色分目录。

- `shared_write(name,text)` 创建不可覆盖的文本记录。可传 CSV、JSON 或 Markdown 文本。另存改稿时换名称。单份上限 64,000 字符，单节点最多 64 份，包含封装合计不超过 4 MiB。
- `shared_read()` 列表分页，`shared_read(note_id=...)` 读取正文，分别按条数和字符数续读。使用返回的 `next_offset`，勿把预览当作全文。
- `send(to,message)` 只接收收件人和正文。行号、回执编号可写在正文中。超过 4000 字符时返回“消息超过 4000 字符，请将正文写入临时文件，send 只发文件编号。”本次发送失败，原角色可继续处理。仅显式调用 `shared_write` 创建文件。
- 共享材料仅供协作。所有获准读取的岗位均可查看，只放允许共享的内容。受限资料仅传允许披露的引用。正式采用前回查原件或计算回执。临时文件不随成果回存，输入和回包可能留在本机日志，外发前检查。禁止执行脚本，禁止通过文件获取新权限。

### 字段和计量核对

`inspect_schema(field="...")` 从当前 Schema 查找声明位置，列出条件分支和数组模板。对数组使用路径、`[]` 或 `[*]` 可预览新增项。标量或暂未登记的子字段可查看声明，不会获得写入修订。写入时按所读版本定位，其他岗位已更新则必须重读。禁止通过整稿改写覆盖已有索引行、主稿编号或只读结果。已计入映射用 mapping.defer 暂缓或 mapping.select 改选。紧凑映射首次操作可自动取得主稿修订，不会跳过并发检查。替换已有内容、通用编辑、正式复核或交付前需显式读取主稿。

`map_candidates` 重复提交完全相同的内容不会产生新的主稿修订，调用仍检查交卷状态、归属和修订。选定供方的 `origin=tool` 记录只在 `ref` 填写回执编号，例如 `provider_aaaaaaaaaaaaaaaaaaaaaaaa`。解释放在 `reason`，不拼接到编号。编号必须与同一行 `adoption.provider_receipt_id` 及本轮真实回执一致。

计入行声明 `fulfillment=included` 且回执的过程、技术或参考交换说明存在截断时，预检和交付记录在 `mapping_warnings` 给出 `scope_truncated`，列明行和截断字段。该提示不判定语义冲突，也不自动排除有证据的计入。需由 Agent 核实具体过程是否覆盖相关服务。

已有行按明确 ID 定位。无行时可直接回交回执。单个候选用 `map_candidates(id,receipt,reason)`。选择供方时用 `basis_quote` 引用计量依据，只有 `included` 用 `scope_quote` 引用覆盖依据。两者填原文短句，或用 `@flow_description`、`@process_description` 等相应字段引用完整短原文。长文本自行摘录。旧工具入参 `basis_field`、`scope_field` 已移除，历史稿仍按原结构读取。引用是否支持采用由作者负责。省略数据库状态时，仅对当前状态未知且通过本轮供方和计入检查的可用行推断服务可用。活动库身份另核。无数据应保留查证位置和缺口。

工具核对可精确定位、紧跟读数的常见单位，未指明制式时保留原写法。明确的情景系数应以具名输入和出处另列。推算主量可通过其原始计算编号参与供方折算。预检和交付的可选 `mapping_warnings` 用于提示多个计入项复用直接读数或由该读数推算附带量的风险。是否重复、是否覆盖所需服务仍须结合计划与供方范围判断，不因共享定额自动排除。

## 映射运行统计

[`mapping_run_stats.py`](../../../src/scripts/mapping_run_stats.py) 按回合和调用编号去重。自定义角色按本轮首次出场顺序记为 `agent_1`、`agent_2` 等。复核按工具返回统计，任何获权角色都可贡献记录。

| 观察项 | 统计口径 |
|---|---|
| 映射已知失败 | [五项映射操作](../../../src/tests/README.md#新版映射回归和本机统计)的失败按参数不符、行未找到、权限拦截、重复拦截、取消、其他工具返回失败和未分类失败互斥计数。参数和行定位按明确的错误码统计，旧日志没有错误码时不从自由文本猜测。仅凭调用失败无法判定稿件或工具有误。 |
| 结果未知 | 映射、查库各报已知失败数和结果未知数。已确认失败但原因不明的调用仍计入已知失败。缺少结果或无法判断成败时，相应失败总数记 `unknown`。 |
| 复核 | `review` 成功表示意见已登记。只按回包中的 `review.verdict` 区分 `checked`、`disputed` 和 `uncertain`。缺失结论时保留 `unknown`，不从正文推断。复核次数不表示终稿已获认可。 |
| 预检和交卷 | `validate` 返回 `valid=false` 计预检失败，调用故障另计。`deliver` 返回 `accepted=false` 计交卷拒收，包含在交卷失败数中。 |

运行时拦截、工具明确拒权、临时文件读写、主动发送和预算回交另有全程计数，避免与映射分项重复相加。是否完成协作由实际发送、接收和后续处理记录核实。

## 系统建模与分析

用 `inspect_system` 检查产品系统、方法和参数。用 `solve_system` 获取环境流清单，按需增加影响方法、贡献目标及单参数情景。用 `read_system_result` 分区读取本轮回执。创建系统需单独授权，默认关闭。详见 [openLCA 操作及限制](../../../harness/tools/control_openlca/README.md)。

## 从依据填写主稿

编辑工具按当前输出类型和角色权限开放写入方式。先读取当前稿件，选一种方式提交。提交成功只推进主稿修订号，核对时用 `read`、`validate`，交卷仍使用 `deliver`。没有相应授权的岗位无法使用快捷写入。通用字段编辑和 JSON Patch 保留。

- 前景整行写入在 `derived` 的数量依据中传本次 `calculation_id`，保留 `fields`、`actor`、`ref`。可以省略行数量及单位和该依据中的公式及输入。展开前核验本轮回执，冲突不予代填。
- 映射沿用 `map_record`、`map_select` 和 `map_summary`。同量纲自动换算复用推算主量的计算编号，保留从计入量到原始依据的完整链条。
- 系统清单和分析可用 `edit(system_result=...)`。提交本轮求解回执号、选择的目标、覆盖范围、资料位置和证据说明。清单补充模型边界。分析只取一个目标，传 system_receipt_id、coverage、upstream、conclusions、limitations。回执只有一个贡献目标时可省略 targets，证据可从回执生成。做参数情景时注明单位和固定条件。工具查找原表索引，按计划装配结果，给占比和变化量生成计算回执。操作不启动新求解，也不修改数据库。
- 有直接因子时用 `edit(factor_analysis=...)`。各行给活动量、因子和单位。共用出处只给 ref，分开引用则给 activity_ref 和 factor_ref。沿用原编号，名称放 label。明确列出 `excluded` 缺项及原因。独立情景用 `changed_id` 指向计入项，选择变化的活动量或因子，指定 `after` 或有符号的 `change_pct`。每项变化都从基准开始。情景 ref 引用变化依据，另核对文字方向与百分比的含义。电子表格的百分比显示与存储值可能不同，需独立核实。工具按明确的单位比和固定范围计算。已有完整贡献表、复杂换算或无法建立关系时仍可按普通字段编辑。
- 后两种方式要求已授权读主稿、读来源、读回执、编辑和计算。采用求解回执还须有读取系统结果的权限。引用可用 `S1#L2` 等本轮资料别名，工具写入完整 ID。整组替换已有内容前先复核并显式指定 `replace=true`。计划字段不可改写。核对署名、证据覆盖、假设和适用范围仍由研究者负责。
