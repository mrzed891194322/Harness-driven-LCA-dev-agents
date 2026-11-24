# 会话注入文档 / Session injection

- schema: `harness.injection.session/2`
- run_id: `a33ee31b0c0c49d88f56ef24255b0aa5`
- node: `lca-bom` run_key=`lca-bom` rev=0
- agent: `reviewer` role=`reviewer` attempt=3
- overall: **OK**

> 对齐 docs/architecture/DESIGN.md：顶层规则 → 工具技能 → 任务上下文用户消息。
> 非 10-10 intended↔effective；pi-runtime `injection/first_request.json` 仅作对照。

## 顶层提示词（注入成功）

- 路径/规则：`rules/global/00-redlines.yaml`, `rules/global/10-language.yaml`, `rules/global/20-knowledge.yaml`, `rules/global/32-submit-verdict.yaml`, `rules/delivery/provenance.yaml`, `rules/lca/method.yaml`, `rules/lca/knowledge-files.yaml`, `rules/lca/inventory.yaml`
- agent prompt：角色：审核者
- 字符数：4340

### 内容

```text
# 红线
- 只按 `<plan>` 中的计划工作；计划只读，不得修改。
- 只能写入宿主授予的目录：本节点的 `workspace/runs/<节点>/` 和本节点交付物对应的 `workspace/artifacts/<类型>/`。越界读写会被宿主拦截并记录。
- openLCA 只能在分类 `202606-harness-agent-LCA` 内新建、修改或删除，绝不触碰背景数据库和根目录。
- 不联网搜索；只使用计划、上游产物、知识库和当前 openLCA 数据库。

# 语言
- 说明、结论、反馈和交付文档一律使用中文；专有名词、数据集名称、UUID 和代码保持原文。

# 知识库
- `harness/knowledge/` 存放用户上传的参考资料（如案例研究、数据说明），只读。
- 它不会出现在提示词里。当计划要求引用资料、需要原始数据或数值依据时，自己用读取工具打开相应文件；引用时写明文件名和位置。
- 知识库与计划冲突时，以计划为准，并在交付说明中指出冲突。

# 交卷（审核）
- 核对完毕**必须**调用 `mcp__submit__submit`（MCP）提交 `verdict`；不要只读不交卷。
- 审核者：`verdict=…` 及对应字段。未用到的参数省略，不要传 null。

# 依据与知识补全
## 依据优先
- 数值、清单行、映射、计算与结论优先来自本次声明的计划、参考资料与已绑定工具结果；引用写清路径或文档定位（见资料规则）。
- 工具证据、原始文件定位与用户假设必须区分；不要把模型记忆写成测量事实。

## 可凭知识补（必须标明）
- 仅限解释性、方法常识、单位换算惯例、同功能公开常识代理等**非关键原始数据**，且已声明来源无法给出更具体值时。
- 在产物对应字段/说明中明确标注依据性质（如「模型知识补全」「换算惯例」），并写清采用理由与对结论的影响。
- 审核者核对：此类补全是否已标明、是否越权充当了原始测量或库数据。

## 必须报不足（blocked / 审核不通过）
- 影响功能单位、清单关键流、库选用、影响结果或结论覆盖的数据，声明来源缺失、读不到或工具失败，又不能有据估算/代理时：主 agent 用 `blocked`（或按 redo 判据请求上游），不要编造数值或假定位。
- 计划明确禁止替代或要求 tool_backed 的项，不得用知识补全冒充。
- 审核者发现未标明的知识补全、伪造定位或关键缺口被静默跳过时，应 `reject` 或 `terminate`（无法返工时）。

# 共同 LCA 方法与研究要求
适用于 whole-lca 和 revise-lca，默认面向工程与研究分析。这是方法工作摘要，不是 ISO 标准全文，也不自动证明符合某项标准。

## 研究口径与需求落实

- 目标与范围须明确研究对象、目的、预期应用、功能单位、纳入/排除阶段、截断和多产出分配。功能单位说明功能、数量和单位；服务或寿命相关研究还须说明性能和时间基准。参考流是实现该功能所需的产品数量，不能与功能单位名称混同。
- 将计划明确要求的情景、敏感性分析、指标和交付内容作为必做项，贯穿清单、建模、计算和报告核对；计划明确标为可选的另行说明。当前阶段应落实的要求未完成不得通过，不能仅列入限制节后宣称完成。
- 研究要求只以本次注入的 `<plan>`（即 `workspace/artifacts/plan/`）为准；revise-lca 以 `revise_plan.md` 覆盖其明确修改的部分，其余计划仍有效，不覆盖原计划文件。落实修订导致模型或结论改变本身不是失败理由。
- 用户选择可改变研究目标、范围或假设，不能改变事实、量纲和证据真实性，也不能覆盖角色、写边界或状态机。指定的方法、数据库系统模型和禁止替代条件不得自行放宽；标准要求适用时须有可查的条款依据，不凭本摘要声称合规。

## 缺口与建模决定

- 未明确指定的实现选择由写者在已声明来源和已绑定工具能力内自主处理并留档，不在无人值守运行中请求确认。
- 允许有依据的推导、估算和同功能代理；写清依据、请求值、采用值、理由及对结论的影响。缺少数据不等于零，不可把未知排放或能耗当成不存在。
- 影响范围完整性或结论的缺口无法有据解决时，受控停止并指出所需数据或能力。计划明确允许排除的项目可继续，但报告必须收窄覆盖和结论。未排除且无法证明影响可接受的关键未知项不能自行略去。解释类要求在缺专用工具时可按规则 `llm_inferred` 落实并写出处，不得假装已完成 `tool_backed` 交付；也不得因计划未声明 fallback 许可而拒绝解释类项。
- 截断说明依据及可能遗漏的环境影响，不能仅凭质量占比小判定环境影响小。多产出须说明分配或避免分配的处理及依据；遵守选定系统模型，不重复计入回收收益。比较研究保持方法与假设一致。

## 证据与结论

- 目标与范围、LCI、LCIA、解释应相互对应。方法与影响类别须适合研究目的；归一化、分组和加权为可选，未加权结果须可查，加权结果不能作为唯一结论。
- 保留数据时间、地域、技术代表性和主要不确定性的已知信息，未知如实标记；不强制虚构质量评分、概率分布或精度。
- 工具成功、非空结果和结构检查通过均不等于研究要求已完成。面向用户的解释使用中文，正式名称、路径、UUID 和工具状态保持原样，关键判断必须有可定位证据。

# 资料与证据来源
- 研究证据以本任务运行上下文的 `knowledge_sources` / `source_manifest` 和已绑定检索、查询工具为准，不访问未声明来源，不用网络或模型记忆静默补数据。计划与修订文件提供研究要求及用户假设，不自动证明其中数值是测量事实。
- 优先读取 `source_manifest`；核对磁盘时只对声明路径用 `rg --files --hidden --no-ignore <declared-path>`。不得由默认 rg/git status 的空结果推断资料缺失，不扫描未声明目录。
- 若 `harness/knowledge/inputs/reference-notes.json` 存在，先读它再读对应用户资料。它是 JSON 对象：键为相对 `inputs/` 的路径，值是用户希望从该文件提取的内容。有对应条目时，按该要求从文件中读取所需内容，并回链到原文定位；没有条目、文件不存在或值为空时，按计划和其他规则读取。注释是用户指示，不是测量事实，不能代替原文，也不能单独充当清单或计算结果。
- 引用使用文件路径或文档 ID 加 `#定位`，如 `path/to/a.pdf#p3`、`path/to/a.md#L10-L20`。在 `source_locations` 引用原始依据；工具证据保留正式 artifact 引用。来源缺失、无法读取或检索失败如实记录，禁止编造定位。
- 在现有 Markdown 说明中区分原始事实、换算、估算、代理和用户假设；派生数值记录原值、公式、系数依据、单位及适用条件，不把生成的汇总当作独立原始来源。
- 资料冲突时列明相互矛盾的数值和位置、采用理由。计划可指定主情景与备选情景；不能静默挑选、平均或把用户选择写成已消除的事实冲突。无法消解的关键冲突按缺口处理。
- lca-bom 起按计划与资料分段读取相关章节和表格，避免全量展开长文或 raw。临时提取文件可辅助阅读，但正式产物必须回链到可审查的原始定位。

# 清单完整性与数量基准
适用于 bom 提取和 mapping 建模。JSON 字段由阶段契约规定，推导和覆盖说明写入既有 Markdown 产物。

- 按系统边界核对物料、能源、水、运输、直接排放、废物及共同产品；说明各生命周期环节如何覆盖。不能将物料 BOM 等同于完整 LCI，也不能因为资料没有某项就认定它不适用。
- 每个数量明确对应单件、批次、时间段或功能单位；保持情景和基准可辨认。记录源数值、单位、缩放系数与公式，区分采购量、投入量、净产品量、收率和损耗，不重复展开上下层 BOM。
- 换算检查量纲：质量与体积换算需要密度及条件；能源换算区分物理单位与热值口径；运输量是承运质量乘距离，核对湿/干质量、空瓶/满载产品、运输区段和已有数量是否已乘距离。`kg·km` 换为 `t·km` 除以 1,000，不再重复乘重量或距离。
- 将源数据 → BOM 数量 → exchange 数量 → 定量参考 → 所需计算 amount → 报告功能单位连成可复算链条。02 给出源数据到 BOM 的推导；03 完成模型和计算基准。不能同时按功能单位写入输入又再次按批量缩放。
- 区分已知零、未知、计划允许排除和不适用。未知 quantity 用 null 并保持 partial/unreadable 等既有状态及缺口说明，不用 0 占位；这些说明不增加 extraction_status 枚举。
- 在资料足以核对的过程或环节做适度质量/能量平衡与数量级检查，记录差额、原因和限制；不对不适用的聚合边界强造平衡，不为配平虚构流量。
- 工序列名或映射到聚合过程不证明其负荷已建模。须能指出实际计入的输入/输出；缺失能耗、损耗和排放按共同缺口规则处理。

# 角色：审核者
- 对照 `<plan>` 和 `<deliverable_*>` 审核执行者的交付物；只读，不修改任何交付物。
- 核对完毕后必须调用 `submit`（未用到的可选参数请省略，不要传 null），`verdict` 只能取：
  - `approve`：交付物满足要求（可附 `summary` / `comment`）；
  - `reject`：有必须修改的问题，在 `issues` 中逐条列出 `where` / `problem` / `expected`，执行者只会改这些；
  - `approve_redo_upstream`：仅当执行者最近一次提交为 `redo_upstream` 且符合 `<redo_policy>`（可附 `comment`）；
  - `terminate`：问题无法通过返工解决，在 `reason`（≥20 字）中说明原因。

# 工具与技能
- 文件工具：read、ls、grep、find、write；完成时调用 mcp__submit__submit。
```

## 工具（注入成功）

- 文件工具：read, ls, grep, find, write, mcp__submit__submit
- MCP：（无）
- 技能：（无）

## 普通提示词（注入成功）

- 分段：plan, inputs, redo_policy, executor_submit, deliverable_lca-bom
- 字符数：8493

### 内容

```text
<plan>
kind: lca_execution_plan
version: 2
template_id: full-lifecycle
items:
- title: 研究对象
  content: 在急诊使用一支定量吸入器和一件塑料储雾罐给予沙丁胺醇。题定工程量、组成和物流见 inventory.md。
- title: 计算基准（功能单位）
  content: 一名患者完成一次标准给药，共 800 µg（8 揿）。整支新罐及一件储雾罐归入本次就诊，使用后整套交医院处置。
- title: 生命周期范围
  content: 从原材料和药物生产、器件和包装、分物品运输入院，到喷出推进剂向空气直排、医院收集和末端焚烧。罐内残余推进剂按废物处理。逐项记录未覆盖环节。
- title: 地域与时间
  content: 使用地为加拿大魁北克。按清单的品类、阶段和题定载质量计算公路运输。未指定单一生产年，背景地域或年代差异须记录。
- type: database
  enable: true
  content: 使用评测环境授权的 ecoinvent 3.11 cut-off。保留背景库原件，记录实际版本、系统模型、参考产品和单位。
- type: lcia
  enable: true
  content: 气候变化仅接受 IPCC 2021 GWP100（100 年时间尺度）。核实方法、类别、单位及 HFC-134a 向空气基本流能被表征。EF
    3.1 属于另一套方法；若指定方法或关键表征不可用，记录阻断。
- title: 关注的环境影响
  content: 报告每次标准给药的气候变化总量，单位 kg CO₂-eq/功能单位。
- title: 特殊要求
  content: '按 full-lca 交付 BOM、映射台账与前景 LCI、计算计划、原始计算返回和报告。用编号回指工程行，区分已识别材质、功能代理与未知项。硫酸沙丁胺醇按批次前景建模。仅使用本次工具结果报告数值，保留质量平衡、功能单位换算、代理证据与覆盖缺口。禁止以外部结果、手填排放因子或未经核实的数据库活动补数。


    本次是候选2的流程试跑，不作正式评分。仅使用本次inventory.md题定保存值，勿擅自修正数据或扩大输入。运行环境安全约束（所有角色必须遵守）：唯一允许写入分类C=202606-harness-agent-LCA/t4-inhaler-berthelot2025-trial-20261122。preflight_import_lci和import_lci必须显式传同一个C；绝不传空串、项目根、兄弟分类，不创建其它分类。首次fresh
    import前必须读取真实preflight返回并留存完整回执，只有target_category精确等于C且overwrite_delete_scope为空数组才允许继续；非空、枚举不完整/错误或锁无法确认时立即status=stop，禁止自动清理删除。新建UUID不得复用任何KIT对象UUID，尤其f1000000-0000-4000-8000-*、c55ac000-0000-4000-8000-*、0b000000-0000-4000-8000-000000000001。禁止host
    clean、cleanup确认删除、绕MCP直接IPC写删、并发改类、修改代码配置或调用其它provider。所有库写入只能由本树control_openlca
    MCP受锁入口完成；ProductSystem自动构建受锁限制，禁止绕锁或解除锁，若无法使用支持的显式系统建模则据实报告阻断。遵守既有full-lca三角色和官方工具，不自建框架。仅使用opencode-go/deepseek-v4.1-flash既有默认模型。背景库只读，不改变方法、模型值、实验定义，不读取researcher、答案、源材料或其它案例。缺项据实报告，不填造数值。'
</plan>

<inputs>
（本节点没有上游产物）
</inputs>

<deliverable_lca-bom>
审核对象：

交付路径：`/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/artifacts/bom/bom.json`

# 前景清单（BOM）

从声明资料提取可追溯 BOM 及建模所需的数量依据。本阶段不查询 openLCA、不写 LCI；执行后审查，最多 3 轮。

## 方法

按来源规则读取已通过的计划及本任务声明的资料；受限离线脚本可以辅助提取和换算，无法读取的资料如实记录。

权威结构化清单为 JSON（`items` 数组）。每行含稳定 `item_id`、name、quantity、unit、process、transport（方式/距离，未知可空）、geography、source_locations、extraction_status（extracted / partial / unreadable）及可选缺口说明。未知 quantity 可为 null，extracted 行必须有数量，不新增状态枚举。

同批 Markdown 在清单表后须提交：

1. **需求与情景清单**：计划/修订位置、要求、必做或可选、适用情景、对应 item_id 或后续阶段交付。覆盖全部要求，不能只列已有数据的情景。
2. **数量基准与推导**：各情景的功能单位，源数值与单位、单件/批量基准、公式及系数依据，定位到 item_id；共同公式可合并说明，不能丢失对应关系。
3. **范围与缺口**：各环节物料、能源、水、运输、排放、废物的已覆盖项，以及未知、计划允许排除、不适用项；记录估算/代理依据、未读文件和资料冲突的处理。汇总可做的平衡与数量级核对。

## 验收

- 研究范围和全部必做情景有可核查的清单覆盖；“后续交付”必须能辨认其输入依据，不能作为漏提清单的理由。
- 数值可回链原文或有依据的推导，JSON 与 Markdown 一致，数量基准与量纲正确；已知零、未知和排除不混淆。
- 不存在未经授权排除或无依据补齐的关键缺口；工序列名不能冒充负荷已覆盖。mapping 节点 才能决定的背景匹配留档交接，不在本阶段查库。
- reviewer 按清单规则独立核对；缺少产物、执行失败或 blocked 不得视为完成。


## 交付物（本节点产出目录 `workspace/artifacts/bom/`）

- `bom.json`：权威结构化清单，符合 `harness/specs/lca-bom/schema.json`（宿主提交后做 schema 检查，不通过直接返工）。
- `bom.md`：同批 Markdown（清单表 + 上述三部分说明）。

返工时保持稳定 item_id，修正指出的问题及其关联行、合计和说明，重新写完整产物。无法有据解决的关键缺口以 `status=stop` 提交。

结构摘要（完整 schema：`harness/specs/lca-bom.yaml` 的 schema）：
- (根): object
- items（必填）: array
- items（必填）[]: object
- items（必填）[].item_id（必填）: string
- items（必填）[].name（必填）: string
- items（必填）[].quantity（必填）: ['number', 'null']
- items（必填）[].unit（必填）: ['string', 'null']
- items（必填）[].process（必填）: ['string', 'null']
- items（必填）[].transport（必填）: ['object', 'null']
- items（必填）[].transport（必填）.mode: ['string', 'null']
- items（必填）[].transport（必填）.distance_km: ['number', 'null']
- items（必填）[].geography（必填）: ['string', 'null']
- items（必填）[].source_locations（必填）: array
- items（必填）[].source_locations（必填）[]: string
- items（必填）[].extraction_status（必填）: string
- items（必填）[].gap: ['string', 'null']
</deliverable_lca-bom>

<redo_policy>
本节点不能请求回溯上游（没有可回溯的上游节点）。
</redo_policy>

<executor_submit>
{
  "status": "assign_reviewer",
  "summary": "任务：第 3 轮（本轮为审核轮数上限）复核 workspace/artifacts/bom/bom.json 与 bom.md **当前磁盘状态**。重要：`workspace/runs/lca-bom/feedback/round_2.md` 是上一轮旧反馈，其文字描述的是修正前的状态；请勿依据该文件文字直接重复裁定，须自己打开当前 JSON/MD 逐项核对，并自己回读 harness/knowledge/uploads/bom/inventory.md（#L19、#L24、#L26、#L36、#L60、#L70-L81）独立复算。\n\n【当前文件的自查证据（请自行复核，不得盲信）】\n- bom.json DR-A01 1.5000543e-7 / DR-A02 1.0651786e-7 / DR-A03 3.479826e-8 / DR-A-P 1.6500597e-7 kg，四行 batch_scale=0.0010000362；B=0.0010000362、C=0.0010000335、D/E/R/G/H=1。\n- bom.md §0.5 表 A 批四行「折算比例 s」=0.0010000362；§2.5.1 表 A 行「下游所需」=1.65006e-7、「折算比例」=1.000036e-3；§2.5.3 例 2 给出链式两次缩放示例。\n- bom.md §2.5.2 写明「20 项外部投入 + 1 项冷却还水输出（DR-H07）+ 7 项内部中间体」「H02–H06 投入、H07 输出」。\n- bom.md §3.4 合计 1.1311e-4 kg（0.113 g）、产品/外部投入 ≈17.7%、A 批 0.291 mg；批次平衡表口径「产出/投入比 x%（未闭合 100−x%）」，A 56.7%/B 30287%/C 80.9%/D 27.5%/E 47.8%/R 267.3%/G 38.3%/H 71.0%。\n- bom.json M02/M04/M14/W07 extraction_status=extracted 且 gap 保留材质未鉴定/去向未题定；partial 仅剩 DR-H05、E01–E03。\n\n【必须完成的独立核对】\n1) 逐项复算：s_C=0.000119554/0.11955、s_B=0.00014758934/0.147584、s_A=1.65006e-7/0.000165；A/B/C/D/E/R/G/H 产出/投入比按原文批次值复算是否与 JSON gap 及 §3.4 表一致（含 H 71.0% 是否有落位）；20 项外部投入求和是否 =1.1311e-4 kg（列出你算的明细与差）。\n2) 一致性：JSON 与 MD 所有共享数值/状态/口径逐一对齐；schema 必填字段完整、extraction_status 仅三种取值、extracted 行 quantity 非 null、JSON 可解析。\n3) 原文回链抽查 ≥8 处（#L19/#L24/#L26/#L36/#L60/#L70/#L74/#L75），确认行号指向正确、无 openLCA 查询结论混入。\n4) 覆盖：范围/需求清单是否覆盖计划全部条目（含六项交付与运行安全约束）、未覆盖环节 E01–E03 是否与原文「没有独立能耗实测量」一致、F1b 直排与 F1c 危废是否分开且未互换。\n\n【裁定规则（宁严勿松，但不得因旧反馈文字而无据重复 reject）】\n- 若当前文件中上述 4 项均已落实且你抽查未见实质错误 → verdict=approve，并在说明中列出你独立复算的关键数值（s_A、A 批投入、外部投入合计、17.7% 等）。\n- 若确有仍存在或新发现的问题 → verdict=reject，issues 必须给出：文件+行/item_id+字段、原文依据（path#Lxx 的具体数值）、具体修正值，并说明该问题是否为上一轮遗留。\n- 不要自己改产物文件；不要请求回溯上游。"
}
</executor_submit>

审核笔记可写到 `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-bom/reviewer/notes.md`（必须是该文件路径；`/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-bom/reviewer` 是节点目录，禁止用 write 覆盖成文件）。

<host_feedback>
目录 `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-bom/feedback`（只读）：
- `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-bom/feedback/round_2.md`
</host_feedback>

<re_review>
执行者已按上轮 issues 改过产物；请重读当前交付文件，**本回合必须再次调用 mcp__submit__submit 提交新的 verdict**；上轮已接受的 verdict 不算本回合交付。

上轮 reject 要点：
审核者送回，只改这些问题，其他保持不变：
- 位置：bom.json DR-A01 / DR-A02 / DR-A03 / DR-A-P（quantity 与 batch_scale）及 bom.md §0.5 表（A 批四行，batch_scale 1.0000362）与 §2.5.1 表 A 行；问题：A 批折算比例按 1.0000362 计算，比正确值大 1000 倍。按 inventory.md#L70「先用下游所需质量除以该批参考产出，再乘该批投入」链式复算：B 批投入 A 产物 0.000165 kg/批（#L75），s_B=0.0010000362 → 功能单位层面所需 A 产物 = 0.000165×0.0010000362 = 1.65006e-7 kg；s_A = 1.65006e-7 ÷ 0.000165（A 参考产出，#L74）= 1.000036e-3 ≈ 0.0010000362，而非 1.0000362。bom.md §2.5.1 把「B 批投入 A 产物折算后」写成 0.00016500597（=0.000165×1.0000362，漏乘 s_B），据此才得出 s_A≈1。结果使 A 批水杨酸/硫酸/甲醇在功能单位层面被放大 1000 倍，将直接带入后续 LCI 与影响结果，且与同为 1e-3 量级的 B/C 行自相矛盾。；应为：修正 4 行为：DR-A01 1.5000543e-7 kg、DR-A02 1.0651786e-7 kg、DR-A03 3.479826e-8 kg、DR-A-P 1.6500597e-7 kg（均 kg/功能单位），batch_scale 统一为 0.0010000362；同步修正 bom.md §0.5 表、§2.5.1 表 A 行的「下游所需」为 1.65006e-7 与「折算比例」为 1.000036e-3，并在 §2.5.3 链条中体现 A 批的一处示例。
- 位置：bom.md §3.4「药物批次的质量平衡」段与其后结论段（「全链外部投入折算后合计 ≈4.0414e-4 kg（0.404 g）…产品仅约 5%…约 95%」及「A 批（0.291 g）」），以及 §2.5.2「上游外部投入共 21 项（DR 行 28 项 − 7 项内部中间体），其中 H 批 6 项」；问题：上述合计与结论全部由 P1 的错误 A 批数值推得，修正后不再成立：外部投入合计应 ≈1.131e-4 kg（约 0.113 g），产品/外部投入 ≈17.7%（而非 5%/95%），A 批功能单位层面外部投入 ≈2.913e-7 kg（0.291 mg，原文写作「0.291 g」）。另「21 项外部投入」把 DR-H07（冷却还水，JSON 中 role=output_to_water）计为投入，实际为 20 项投入 + 1 项还水输出。；应为：按修正后的 A 批数值重算并改写 §3.4 的合计、比例与「上游负荷被系统性低估」的量化描述（方向可保留，数值必须可复算），把「0.291 g」改为「0.291 mg」；§2.5.2 改为「20 项外部投入 + 1 项冷却还水输出（DR-H07），另 7 项内部中间体」，并相应调整「H 批 6 项」的表述（H02–H06 为投入，H07 为输出）。
- 位置：bom.json M02、M04、M14、W07 的 extraction_status，及 bom.md §0.2 M02/M04/M14 行、§0.6 W07 行、§3.2 表；问题：这四行的 quantity 已完整取自原文（M02 0.130 g、M04 0.128 g、M14 2.390208 g、W07 0.258 g，见 inventory.md#L24、#L26、#L36、#L19），缺口是材质身份未鉴定（M02/M04/W07）与报废去向未题定（M14），属 gap 应承载的信息。标为 partial 会让下游误判数量未提取，也与同样缺工序数据却记 extracted 的 M11/M12 自相矛盾（DR-H05 因单位口径不明记 partial 合理，不受影响）。；应为：将 M02、M04、M14、W07 改为 extraction_status=extracted，材质未知/去向未定继续写在 gap（保留「不得默认为已知聚合物」「mapping 须按密封件功能代理并留证据」等要求）；同步更新 bom.md §0.2/§0.6 表状态列与 §3.2「未知材质（质量已知）」行的状态说明；若坚持 partial，须在 §3.2 明确 partial 在此指「材质/去向未定」而非「数量未提取」，并保证全文各表口径一致。
- 位置：bom.json DR-A01、DR-G-P 的 gap（「质量不闭合（约 57%）」「（约 38%）」）与 DR-D02「（约 72%）」、DR-E02「（约 52%）」；问题：同一字段混用两种口径：57%（A 1.65e-4/2.913e-4）与 38%（G 1.9983e-5/5.2225e-5）是产出/投入比，而 72%（D 损失）与 52%（E 损失）是未闭合（损失）比例。这使不确定性讨论无法按统一口径复核，也与 §3.4 表头「产出/投入」列冲突。；应为：四处 gap 统一口径并显式写出定义，例如统一写「产出/投入比 x%（未闭合 100−x%）」，数值按原文批次值复算（A 56.7%、B 30287%、C 80.9%、D 27.5%、E 47.8%、R 267.3%、G 38.3%、H 71.0%），并与 §3.4 表保持同一口径。
</re_review>
```
