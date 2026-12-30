# 工作区、日志与正式交付

每个项目有两处存储。宿主管理 `.local/projects/<pid>/` 的长期档案。研究任务使用 `workspace/projects/<pid>/` 中的本轮副本。普通任务只读取明确选择的文件，不从其他任务的临时目录找文件。

## 一轮任务

1. 预览时核实计划、所选资料与权限。预览不会清空工作区。
2. 启动时取得项目运行锁，核对输入。只重建这个项目的工作区，不清空 `workspace/` 根目录、其他项目或长期库。
3. 宿主装入本轮资料、本轮输出结构定义和独立初稿。系统按 ID 提供非 PDF 资料，独立 PDF 服务只读本轮获准副本。主稿、Schema 和所选文件经控制服务访问。
4. 运行期间，所有有写权限的角色编辑同一份主稿。拒收时原稿留在原处，角色交接保持同一份稿。
5. 结束后宿主将工作稿、编辑、检查点、接收记录和成功提交的版本回存到项目档案。面板下载以正式历史为准。任务执行中产生的时间线直接写入长期库。

## 文件分别放在哪里

以下位置相对于 `workspace/projects/<pid>/`。

| 路径 | 内容 |
|---|---|
| `sources/<id>/raw` | 本轮选定的原件副本，原名仅作元数据。 |
| `schemas/<id>.json` | 此次使用的结构定义。角色修改的是数据实例。 |
| `runs/<run_id>/systems/<system_receipt_id>.json` | 本次系统求解回执。采用后在正式版本 manifest.systems 按编号保存。 |
| `runs/<run_id>/nodes/` | 角色会话与回合临时文件。工作区重建时清除。 |
| `runs/<run_id>/calculations/<calculation_id>.json` | 本轮可引用的计算回执。角色用 ID 引用，不能指定路径。 |
| `runs/<run_id>/providers/<provider_receipt_id>.json` | 本轮只读查库工具签发的配对证据。换轮重新查询。 |
| `current/<类型>.json` | 每种业务成果的固定工作稿，如 `foreground.json` 或 `mapping.json`。 |

以下位置相对于 `.local/projects/<pid>/`。

| 路径 | 内容 |
|---|---|
| `sources/<id>/raw`、`info.json` | 上传原件及名称、摘要和备注。后续任务按 ID 选择。 |
| `sources/user-annotations-<摘要>/raw`、`info.json` | 汇总用户注释的 Markdown 文档，以完整资料 ID 链接对应文件。`info.json` 标记 `kind=user_annotations`。每轮只装入本轮资料的注释，角色通过控制服务读取；该文档不列为上传资料，也不作为主清单。 |
| `current/`、`states/` | 回存的工作稿及归属、修订、父版和摘要。 |
| `records/<节点执行标识>/` | 起点、逐次编辑、可选的 reviews.json、检查点和接收回执。 |
| `records/<run_id>--0/calculations.json` | 本轮有计算回执时保存全集，含试算和随工作稿载入的回执。 |
| `history/<类型>/vN/` | 成果 JSON 与 `manifest.json`。下载包按指定版本生成。 |
| `runs/<run_id>/` | 该次任务的 `plan.json`、`state.json` 和 `logs.jsonl`。 |

## 共享稿与交卷

`read()` 让服务记录角色最近读取的修订。`edit` 按 JSON Patch 修改，允许草稿暂不完整。旧修订不能覆盖新值，发生冲突应重读。编辑记录保留操作者和补丁。

只有指定交卷人能调用 `deliver()`。主动交接后，交卷人可沿用本次节点运行内自己已读或已编辑的修订直接提交。其他角色的读取、自动读取、预算回交和重新启动不传递交卷资格。修改或复核仍要在当前回合先读稿。服务在写锁下校验同一个修订。拒收时返回字段错误，交卷人决定如何处理。接收后登记正式版本，再发布回执。重复提交同一执行标识返回原回执，迟到的写入失效。

映射只编辑映射稿，项目内前景清单不变。工作稿可在暂停后补料。面板暂时锁定已交付版本的修订入口，既有正式版本仍可查看和下载。

## 清单行与映射

`foreground@5` 的非空清单用 `reference_flow` 给出交付基准。每行用稳定的 `id` 标识，`role` 指明它在清单中的用途。下表列出分组条件。还需核对行状态、交换类别及选择依据。

| `role` | 填写要求 | 允许标为 `matched` 或 `proxy` 的条件 |
|---|---|---|
| `flow` 独立流 | 填写方向与交换类别 | 不受汇总口径限制 |
| `total` 汇总或小计 | 小计用 `parent_id` 指向直接上级。选 `components` 时至少有一个直接子项 | 本行选 `map_as=total` 且所有上级选 `components` |
| `component` 分项 | `parent_id` 指向同一清单的汇总行 | 所有上级均选 `map_as=components` |
| `observation` 原始流 | 保留原基准的量、单位、方向及交换类别，换算后另列交付基准流 | 不参与映射 |
| `parameter` 参数 | 用 `flow` 命名，可保留速率，不填 `direction` 和 `exchange` | 不参与映射 |

独立流、汇总和分项均按交付基准计量。台账覆盖的整年若就是交付基准，可直接用年度流。按件交付时，原年度流可作为 `observation` 参与计算。汇总关系与计算依赖分别检查循环。分组只决定允许匹配的范围。总量是否等于分项之和、某一流是否应当映射，由研究者或 Agent 判断。

旧版 @1、@2、@3、@4 的定义冻结在 [legacy](../../harness/schemas/legacy/)。可以按原结构只读映射，系统不推断旧行的分组。修订时在新版工作稿中回查证据、补齐角色与汇总口径，原版保留。

## 计算精度与结果验收

新计算回执用 `exact` 保留整数或有理数，`decimal` 提供至多 34 位有效数字的十进制表示，`quantity` 是未按显示位数舍入的 JSON 数字。指定 `places` 只增加展示用的 `rounded_quantity`。后续计算按回执编号读取原分数，正式成果和计量行采用 `quantity`，禁止拿展示值替代操作数。历史舍入回执按旧格式核对后仍可读取，原件和历史版本不改写。

工业案例对照独立参考答案时，逐项检查 `|交付量 − 参考量| ≤ 0.01 × |参考量|`。接近零时按测试定义的单位设置绝对容差。负值、情景绝对变化、相对变化、贡献率各用本项的参考值。不同层级的偏差不能叠加。数值判分位于外部验收脚本。结构校验、原件读数、单位、依据、计划、回执与内部恒等式沿用各自校验，不能以 1% 为由更改已采用的回执或放过缺证数据。

## 部分交付与计划范围

按本次计划判断完整度。计划内缺项可用 `coverage=partial` 并列出 `gaps`。已有数值的引用、单位、回执和可判定的平衡关系仍须成立。计划只要求装配时，完成交换与过程核对即可交付 `stage=assembly` 和 `coverage=complete`。未要求的后续步骤写入边界说明。禁止用零替代未知值。

- 前景按原件的明确文本行或 XLSX 单格核对原始读数。修正另存，采用值和跨行计算须与当前依据一致。引用能定位到一行并不能确认该行内的业务列、条件和含义。
- 背景映射用 `parent_id` 指向同一张映射表内的上级汇总行。汇总已计入时，不能再计入其任何后代。数量和供方相同的独立记录可分别计入。未注明的重叠关系仍需人工判断。
- 系统建模逐个核对已知过程的产出、倍率、最终需求与供方连接。缺项只影响依赖它的等式。求解值还需核对本轮回执的系统、条目和单位。
- 仅有已覆盖小计时使用 `metric.subtotal`，不报告相对于完整总量的比例。做局部情景时，`metric.subtotal_scope` 列出 `included` 和 `excluded`。每个情景写 `scope=subtotal`，只给相同范围的结果和绝对变化。因子重算指定已覆盖的 `changed_id` 和 `changed_field`。若有全量基准但分解不全，按分析节点说明保留未分解的带符号差额。
- 复核意见以版本清单的 `reviews` 为准。同版标记只表示意见对应当前稿，意见的范围和结论需单独阅读。修改后仍保留原意见。

## 背景映射交付

新建背景映射使用 [mapping@4](../../harness/schemas/mapping.json)。历史 [mapping@3](../../harness/schemas/legacy/mapping-v3.json)、[mapping@2](../../harness/schemas/legacy/mapping-v2.json) 和 [mapping@1](../../harness/schemas/legacy/mapping-v1.json) 保留原格式。正式版本的 `manifest.json` 记录输入方式、来源 ID、文件摘要和运行信息。

- 计划可选 `process_type`。从冻结的计划写入 `manifest.metadata.process_type`。限定时对每条 `ready` 的本轮供方回执核对 `UNIT_PROCESS` 或 `LCI_RESULT`。缺失或冲突时保留候选或暂缓，其他独立行可照常计入。未指定时不限制，不从任意数据库名称推断类型。类型一致不代表数据库版本、计量或服务范围正确。
- 直接使用资料时，每行至少有一条 `origin=source`、`ref=完整资料ID#定位` 及 `raw`。已知数量用 `fields` 指明 quantity 的读数或推算。换算至供方参考单位时另记 `conversion` 的量、单位、公式和依据。按相同位置、流名、数量和单位检查明显重复，无法自动判断用不同写法描述的同一笔采购。
- 上传既有清单时，按普通原件引用本轮资料 ID、原版及对应位置。核对分组、计量基准及缺口，避免重复计入。历史版本的 inventory_id 只供回查。
- `matched` 与 `proxy` 需要已知量、单位、选中候选及检索依据。只读检索员可用 `validate_providers_batch` 核对过程及参考流。候选未核实时用 `pending`，实际检索无合适项才用 `unmatched`。库不可达或不符时分别记录 `context.database_status=unavailable` 或 `mismatch`。IPC 连通与活动库身份分开记录，库名和版本不能核实时由本机研究者核实。
- 有未决项时交 `partial` 并填 `gaps`。查证后没有条目可交时填 `no_data`、空 items、非空 gaps 与 evidence。直接使用原件时至少给出一条“完整资料ID#查证范围及结果”。不可读文件应先处理读取故障，不能据此断言没有数据。

### 从供方选择到可计入量

1. 有明确基准就保留名称、数量、单位及原始 `ref`。工作区核对 XLSX 单格字面量、纯文本明确行号及指向这些位置的计算输入。推算产出基准时用 `map_summary(reference_flow={name, calculation_id})` 绑定本轮具名计算。原始输入保留完整资料 ID#位置，基准的 `ref` 保存计算编号，归档量、单位、公式和上游回执。单件定额不能代替整批产出。系统核对引用与数值，计划含义、单位文字和各项用量是否属于同一批次仍须复核。
2. 检索角色对拟选组合调用 `control_openlca.inspect_provider(process_id, flow_id)`。将本次返回的 `provider_receipt_id` 同时写入 `adoption` 和 `fields` 含 `selected` 的工具证据 `ref`。候选中的过程、参考流 ID 及供方单位必须和回执一致。调用失败则保留候选、标记 `pending`，不填选定项。
3. 在 `adoption` 写明 `basis` 为相同、已折算或待核（`same / converted / unknown`），在 `basis_reason` 解释原物理量与参考量的关系。计入前用 `basis_quote` 摘录供方回执中的流名或相关说明原文。能核对摘录是否存在，不能自动判定摘录是否支持研究者的解释。单位相同也可能需要折算。
4. 在 `boundary` 区分 `clear / overlap / unknown`，说明 `boundary_reason`，用 `related_ids` 引用可能覆盖同一服务的其他映射行。运输提示只涵盖直接质量与距离乘积输入。存在运输或无法判断时，用 `transport_review` 标注无关、已证实区段不同或未决（`unrelated / distinct / unresolved`）。发现运输不等于重复，未检出也不能排除嵌套运输。已声明的边界冲突组合不得计入。
5. 供方折算用 `calculation.convert` 或 `calculation.evaluate` 的具名 `inputs`，计算链中须保留原量、原单位。填写 `conversion` 的 `quantity`、`unit`、`formula`、`calculation_id` 和出处 `ref`，前四项照录回执。清单输入用 `item_id` 关联时核对已知量。原件主量本身若为推算值，另为字段 `quantity` 的 `derived` 提供公式和回执。只在折算时改变数量，请把推算指向 `conversion.quantity`。公式和结果一致不能证明选用的公式适合研究目标。
6. 未决项用 `adoption.status=held` 和 `coverage=partial`，不阻塞无关项目。已核实的选定项用 `ready`，要求库可用、基准已知、边界已明确。仅宿主在正式交卷时生成 `manifest.accounting`。每条含行 ID、过程、流、计入量、单位和供方回执 ID，供方量取折算值或同口径原量。没有可用项时为空数组。不要仅凭 `selected`、`matched` 或 `coverage` 建账。

`manifest.provider_receipts` 与 `manifest.calculations` 保存实际引用证据。查库回执按运行隔离，续跑或重新选择时必须重新核验。本版保留实际引用的备选、排除依据和补充计算回执。未引用的试查不进入版本包。包可能含授权库说明，分享前需核对权限、选取脱敏字段。映射不执行数据库写入或产品系统计算。

### 核对服务是否齐全

新交付除了重叠检查，还要解释计划要求的服务由谁覆盖。每个选定项的 `adoption.fulfillment` 按研究范围填写。

| 取值 | 查证要求 |
|---|---|
| `included` | 在 `scope_quote` 摘录所选过程、技术或参考交换说明中支持覆盖的文字。工具核对原文，研究者核对含义。 |
| `separate` | `covered_by` 引用另一条提供所需服务的行。该行须可计入才可同时计入本行。禁止自引、失效关联和循环。 |
| `not_required` | 计划未要求该附加环节。用 `boundary_reason` 说明范围。未找到服务记录不足以使用此值。 |
| `missing`、`unknown` | 确认缺失或无法判断时保留选定项，标记 `held`，在 `gaps` 记录影响。 |

实际读数与目标量不一致且无法换算时，只将读数放入对应观察字段，目标 `quantity` 与 `unit` 留空。已知用量仅缺地区时可以保留该用量。没有供方证据的行保持 `pending`。

纯文本用原件 ID 加 `#L12` 或 `#L12-L14`，物理行从 1 开始，包括标题与中间空行。普通段落号和业务编号仍由人核对。文字定位可以验证数值在该行出现，不能替代字段含义和单位判断。XLSX 单格读取保留字面值，公式和日期不自动采用。

版本包保留在选择、备选、取舍及缺口中以完整编号引用的本轮供方与计算回执，沿计算依赖收录上游。只有通过校验的主行可计入。缺失的回执需要重查。正文中的旧状态不会自动改写，应以结构化决定为准，避免在文字中重复抄写。

## 原件读数和修正

一条 `source` 表示一个原件字段。下例采用合成数据。原件标为 12 kg，编辑者对照更正单提出 15 kg，决定采用后才将行数量写成 15 kg。以下是该行的部分字段。

```json
{
  "role": "flow",
  "quantity": 15,
  "unit": "kg",
  "trace": [{
    "fields": ["quantity"],
    "origin": "source",
    "actor": "reader",
    "ref": "s-demo#p.2@0.5,0,1,0.5",
    "raw": {"value": 12, "unit": "kg"},
    "correction": {
      "value": 15, "actor": "editor",
      "reason": "更正单第 3 行列明额外领用的 3 kg",
      "decision": "adopted"
    }
  }]
}
```

- `raw` 照录原件读数。数值要附单位，无量纲用 `1`。同一行、同一字段和出处下，更新已有读数时要保留原值。整稿替换也检查这一点。历史正式版和编辑记录保留在项目中。
- `correction` 独立记录建议、提出者、理由与决定，沿用原单位。未提出修正时省略。上例若用 `proposed` 或 `rejected`，直接采用的数量仍是 12。无法定量时用 `unknown` 和缺口。采用修正不表示独立复核通过。
- 换算时给原始读数单独命名，如 `daily_water`。推算的总量另写 `origin=derived`。同行输入用 `observation` 指向读数字段，按采用值及原单位核对。换算和假设不填入 `raw`。
- 跨行输入用 `item_id` 指向本清单另一条 `known` 行，沿用该行的数量和单位。需要该行未舍入的值时，再附上它采用的 `calculation_id`。同一输入不能同时用 `observation` 与 `item_id`。行顺序不限，禁止自引或循环引用。`parent_id` 仅表达分组。

## 计算回执

前景工作稿可按 `item_id` 取值。计算回执中的 `source_revision` 标明读取的工作稿修订号。上游已采用计算结果时，输入同时绑定行和回执，使用未舍入量。预检按实际依赖核对，不因无关编辑要求整稿重算。@5 也沿中间回执核对行引用。修改上游后，按提示从直接依赖往下游逐层重算，更新稿中采用的回执。工具不会自行改写任何行。

1. 采用[计算工具](MCP_TOOLS.md#计算服务)的结果时，将返回的 `quantity`、`unit` 写入清单行。在 `fields` 含 `quantity` 的 `derived` 记录中保留依据 `ref`，照录 `calculation_id`、`formula` 和展开后的 `inputs`。纯数字公式的回执允许 `inputs=[]`。手工推算可不填 ID，仍须给出依据、公式和非空输入。
2. 预检和交卷会核对显式引用的回执。行数量、单位、公式和输入必须一致。输入中引用的上游回执按其未舍入值和单位核对。缺失或不一致时返回字段错误，由交卷人决定如何修订。校验器不执行稿件中的公式，原件解读和量纲由研究者或 Agent 核实。
3. 正式版本的 `manifest.json` 顶层 `calculations` 按 ID 保存采用的回执及其上游回执。中间试算无需单列成行。未引用回执时可无该字段。排查全部试算时查本轮 `records/<run_id>--0/calculations.json`，调用者和失败原因查 `logs.jsonl`。
4. 从项目内正式版本修订时，宿主随父版载入其回执。接续已回存工作稿时载入上轮归档的回执。外部 JSON 里仅有编号时，若本轮无对应回执，须重新计算后才能以该工具结果交付。

### 辅助计算如何随版本保存

交卷时，宿主按当前稿、上下文说明、各次复核意见及未重审说明中的完整 `calc_` 编号，在本轮计算目录核对回执和上游依赖。原始读数 `raw`、原文引句 `quote`、`basis_quote`、`scope_quote` 以及未选资料不触发收集。辅助附件随正式历史下载，交卷操作不会借此向角色返回额外回执。

- `manifest.calculations` 沿用原有的业务校验规则，含已采用结果、上游依赖及映射决策中必须核实的试算。
- `manifest.supporting_calculations` 另存其余有引用且通过核验的回执及依赖。两处不重复保存。辅助回执只证明曾执行相应计算，不改变采用量、计量行或复核结论。检索某个编号时先查前者，再查后者。
- `manifest.unresolved_calculations` 按编号记录无法核实的额外提及。`unavailable` 表示本轮无可用回执，`invalid_dependency` 表示依赖缺失、成环或输入值与单位不符。旧材料里的编号不会从别轮取回。请核对相应说明，不能用这些编号证明数值。正式采用项和映射决策中必核的引用缺失时仍拒收。

## 继续与重新启动

「继续本次运行」会生成新的运行编号。宿主先重建该项目工作区，装入之前选择的资料、追加的证据与说明，以及已回存的工作稿，再从待处理节点的入口执行。旧会话、临时文件和角色执行位置不随之恢复。异常中断后的自动断点恢复留待后续实现。

## 长期日志

`journal.Journal` 向每次运行独立的 `logs.jsonl` 追加事件，包含已选输入摘要、工具调用与返回、角色交接、拒收、成果与结束状态。`seq` 给出轮内顺序，`call_id` 将工具调用和返回配对。再次启动后通过 `restart_of` 关联前一轮。界面只显示最近一次运行的最后 300 条预览事件。运行详情通过 `GET /api/lca/projects/{pid}/runs/{run_id}/activity` 只读获取该轮日志，按时间顺序和角色回合展示；`tool_call` 与 `tool_result` 按 `call_id` 合并为一条，超长参数和返回值只显示开头。缺少日志时使用 `state.json` 中的预览事件。

查看[按运行编号排查](../../.agents/skills/code-dev/references/debug.md)。备份前确认宿主已完成回存，再备份相应的项目目录。正式 ZIP 不包含整套研究档案。日志中可能有研究数据，分享前需检查。

## 复核和调试

有权限的角色调用 `review` 后，宿主在该节点记录作者、时间、意见、条目范围、修订和摘要。接收时写入 `manifest.json` 的 `reviews`。其中 `same_revision` 只表示稿件与复核时一致。后续修改不会自动获得核签。未邀请复核也可交卷。

已有复核记录但本版没有时，交卷人的 `validate()` 另附 `review_warning`。这不改变结构校验的 `valid`。交卷人可以自行送回复核，或用 `deliver(unreviewed_reason=理由)` 说明为何接受没有同版复核的终稿。理由随正式版本写入 `manifest.unreviewed_reason`，旧记录的 `same_revision` 仍为 false。两者都没有时，提交返回 `review_outdated`，保留本回合及工作稿。

需要回传时使用[调试脚本](../../src/tests/cases/foreground/README.md)。本机仍保留逐次操作，单独的调试 ZIP 只保留筛选后的事件、摘要、观察记录模板和成功交付件。正式文件仍可含引文。
