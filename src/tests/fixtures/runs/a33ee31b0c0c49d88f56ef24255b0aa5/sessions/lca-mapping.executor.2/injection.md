# 会话注入文档 / Session injection

- schema: `harness.injection.session/2`
- run_id: `a33ee31b0c0c49d88f56ef24255b0aa5`
- node: `lca-mapping` run_key=`lca-mapping` rev=0
- agent: `executor` role=`assistant` attempt=2
- overall: **OK**

> 对齐 docs/architecture/DESIGN.md：顶层规则 → 工具技能 → 任务上下文用户消息。
> 非 10-10 intended↔effective；pi-runtime `injection/first_request.json` 仅作对照。

## 顶层提示词（注入成功）

- 路径/规则：`rules/global/00-redlines.yaml`, `rules/global/10-language.yaml`, `rules/global/20-knowledge.yaml`, `rules/lca/method.yaml`, `rules/lca/inventory.yaml`, `rules/lca/mapping.yaml`, `rules/lca/openlca.yaml`
- agent prompt：角色：执行者（写作者助手）
- 字符数：3870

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

# 清单完整性与数量基准
适用于 bom 提取和 mapping 建模。JSON 字段由阶段契约规定，推导和覆盖说明写入既有 Markdown 产物。

- 按系统边界核对物料、能源、水、运输、直接排放、废物及共同产品；说明各生命周期环节如何覆盖。不能将物料 BOM 等同于完整 LCI，也不能因为资料没有某项就认定它不适用。
- 每个数量明确对应单件、批次、时间段或功能单位；保持情景和基准可辨认。记录源数值、单位、缩放系数与公式，区分采购量、投入量、净产品量、收率和损耗，不重复展开上下层 BOM。
- 换算检查量纲：质量与体积换算需要密度及条件；能源换算区分物理单位与热值口径；运输量是承运质量乘距离，核对湿/干质量、空瓶/满载产品、运输区段和已有数量是否已乘距离。`kg·km` 换为 `t·km` 除以 1,000，不再重复乘重量或距离。
- 将源数据 → BOM 数量 → exchange 数量 → 定量参考 → 所需计算 amount → 报告功能单位连成可复算链条。02 给出源数据到 BOM 的推导；03 完成模型和计算基准。不能同时按功能单位写入输入又再次按批量缩放。
- 区分已知零、未知、计划允许排除和不适用。未知 quantity 用 null 并保持 partial/unreadable 等既有状态及缺口说明，不用 0 占位；这些说明不增加 extraction_status 枚举。
- 在资料足以核对的过程或环节做适度质量/能量平衡与数量级检查，记录差额、原因和限制；不对不适用的聚合边界强造平衡，不为配平虚构流量。
- 工序列名或映射到聚合过程不证明其负荷已建模。须能指出实际计入的输入/输出；缺失能耗、损耗和排放按共同缺口规则处理。

# 背景适配与前景建模
- 候选先核功能、参考产品、物理量/参考单位、技术路线和系统模型，再比较地域、时间代表性及数据质量。名称相近、UUID 存在或单位相同都不足以证明适配。
- 区分原生/再生、产品/加工服务、货运/基础设施、生产/市场和废物处理。市场可能含生产供应、运输和损耗；显式运输或损耗不得与已有范围重叠。加工数据是否已含原料、聚合数据是否已含某阶段、回收信用是否重复，也须有依据核对。
- 精确地域无候选时，可以选择功能、技术、单位和系统模型适配的区域或其他地域代理，并说明代表性；RoW/GLO 不是强制回退。地域别名不一致本身不构成错配，实际代表性不合适则不能仅靠备注通过。
- 记录请求值、选用值、正式名称/UUID、查询词或证据引用、候选取舍、代表性缺口和限制。无法获得的元数据如实标未知，不从名字推断年份、技术、覆盖范围或数据库版本已获验证。
- 已有背景 Flow、Process/Provider、单位/流属性和方法必须来自正式工具查询。背景库里已有的 Flow、Process、ProductSystem 只写在交换的 `flow.@id`、`defaultProvider.@id` 里，不要在 `LCI/flows/`、`LCI/processes/`、`LCI/product_systems/` 再放一份以该 UUID 为文件自身 `@id` 的实体；导入会按这个 `@id` 覆盖原记录。新建前景 Flow、Process、Product System 可生成 UUID，须稳定、一致，且不把自建 UUID 冒充数据库查询结果。导入后核对前景实体和连接。
- 前景聚合允许多条 BOM 行归入同一过程，但要明确每条行的负荷计入何处、是中间连接还是仅作范围记录；排除项不得伪装成已有背景映射。已明确排除的行在说明中留档，不为凑齐字段生成虚假 Provider。
- 用现有工具、资料和数据集文档核查边界；工具未暴露的细节不能当作已检查。若无法排除影响结论的重复计算或功能错配，停止并报告缺口。不能通过更换用户指定方法、系统模型或禁止替代对象来强行完成。

方法参考：[ecoinvent 市场活动](https://support.ecoinvent.org/market-activities)说明市场运输、损耗和直接供应的区别；此链接是规则的方法依据，不额外授权运行任务联网检索。

# openLCA 红线（v5）
- 只通过已注册的 `control_openlca` MCP 工具访问 openLCA，不用脚本或其他途径绕过；工具的调用顺序和用法以各工具说明为准。
- 只能在项目分类 `202606-harness-agent-LCA` 内新建、修改或删除；绝不改动 ecoinvent 等背景数据库，不改 openLCA 根目录。
- 无法确认 openLCA 操作的结果时停止，并以 `stop` 提交。

# 角色：执行者（写作者助手）
- 按 `<plan>` 和 `<deliverable_*>` 的要求产出交付物，写到指定路径。
- 有 `<rework>` 时，只修改其中列出的问题，其他内容保持不变。
- **不要调用 `submit`**（本角色无交卷）；写完文件后结束本回合，由编排者继续。

# 工具与技能
- 文件工具：read、ls、grep、find、write、edit；本角色无交卷；写完产物后结束本回合即可（不要调用 mcp__submit__submit）。
- MCP：control_openlca
```

## 工具（注入成功）

- 文件工具：read, ls, grep, find, write, edit
- MCP：control_openlca
- MCP 工具：mcp__control_openlca__health_check, mcp__control_openlca__query_descriptors, mcp__control_openlca__query_descriptors_batch, mcp__control_openlca__get_process_details, mcp__control_openlca__get_flow_providers, mcp__control_openlca__validate_providers_batch, mcp__control_openlca__preflight_import_lci, mcp__control_openlca__get_import_operation, mcp__control_openlca__get_model_graph, mcp__control_openlca__import_lci, mcp__control_openlca__calculate_product_system
- 技能：（无）

## 普通提示词（注入成功）

- 分段：plan, inputs, rework, redo_policy, deliverable_lca-mapping
- 字符数：8574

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
- `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/artifacts/bom/bom.json`（文件，上游产物，只读）
</inputs>

<deliverable_lca-mapping>
交付路径：`/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/artifacts/mapping/mapping.json`

# 背景映射与 LCI

为 BOM 中需要建模的活动选择背景数据并建立可导入 LCI，完成所有需要改变模型的必做情景。执行后审查，最多 3 轮；本阶段禁止导入。

## 方法

遵守共同方法、清单、映射与工具规则。mapping JSON 的 items 每行对应 BOM item_id，包含选用 Flow / Process / Provider 的名称与 UUID、请求/实际地域、中文 selection_reason 和候选摘要。每个 BOM item_id 仍有且仅有一条映射；一条行涉及多个情景或 exchange 的对应关系写在 Markdown，不用复制 item_id 破坏覆盖关系。

新建前景实体的名称和 UUID 明确标为本次创建；背景实体须正式查询。仅作范围记录或计划已允许排除的行，在 selection_reason 明说“不计入模型”及依据，不适用的实体字段可留空，不虚构 Provider。实际计入聚合过程的行须指出负荷承接关系。

LCI 目录保持 flows/、processes/、product_systems/ 中一文件一实体的 JSON-LD，以及 LCI 根目录的 `human_readable_mapping.md`。背景实体不作为 LCI 实体文件提交，只在前景过程的交换里引用其 UUID。

JSON-LD 保持现有导入契约：exchange 显式布尔 isInput；每个 Process 恰好一个输出 isQuantitativeReference=true；需要供应过程的前景输入给 defaultProvider；Product System 使用 linkingMode=auto、preferDefaultProviders=true，不用 processLinks 预置待导入拓扑，不使用 input / quantitativeReference 别名；auto 模式不要写残缺 refExchange（仅 @type/@id、无 internalId），交给宿主/importer 从自动链接结果填参考流；若显式写 refExchange 则必须带可用 internalId。无法用当前导入契约表达的必做模型如实报告能力缺口，不改工具绕过。

`human_readable_mapping.md` 必须包含：

1. **情景与需求对应**：每个必做情景的 Product System、参考过程/流、本次创建的实体及其对应要求。不同模型情景用不同 Product System；灵敏度所需的模型变体也在本阶段建好并审核。
2. **数量换算链**：源数据和 BOM item_id → exchange 数量/单位 → 定量参考输出 → 实现功能单位所需的参考流数量/单位 → report 节点应使用的 amount。同步 JSON-LD、mapping 描述及此说明，不能只改一处目标量。
3. **适配与覆盖**：候选查询证据、选用依据和代表性缺口；聚合/背景活动、计划允许排除项和未解决项；市场与显式运输、原料与加工、聚合与分步过程、回收信用的重复计算核查及依据。

示例 UUID 仅展示结构，不能当作查询结果。

## 验收

- 每个 BOM item_id 的处理可追溯，功能适配、代表性、负荷覆盖和排除有依据，无关键未解决的错配或重复计算。
- 所有必做模型情景齐全；数量换算链完整、可复算且与实际实体一致，不能把 targetAmount 文字当作计算依据的全部。
- 背景实体有正式证据，新建前景 UUID 稳定一致；Provider–Flow 关系验证针对最终模型，后续修改后刷新失效证据。交卷前最后一步：LCI 和 mapping 定稿后，对最终模型调用一次 `validate_providers_batch` 覆盖全部背景 provider/flow 对；这之后不要再改 LCI 或 mapping，改了就必须重新验证。
- 未导入；需要修改上游 BOM/计划时停止并交回上游审查，不在本阶段静默改已审输入。


## 交付物（本节点产出目录 `workspace/artifacts/mapping/`）

- `mapping.json`：符合 `harness/specs/lca-mapping/schema.json`（宿主做 schema 检查）。
- `LCI/`：JSON-LD 实体目录（flows/、processes/、product_systems/）及 `LCI/human_readable_mapping.md`。

上游 BOM 在 `workspace/artifacts/bom/`（只读）。查询结果带 `project_scope`：只有 `background` 能当 provider 证据；`uncategorized` 和非本 run 的 `project` 实体都不能。需要修改上游 BOM/计划时以 `status=stop` 提交并写明原因，不静默改上游。

结构摘要（完整 schema：`harness/specs/lca-mapping.yaml` 的 schema）：
- (根): object
- items（必填）: array
- items（必填）[]: object
- items（必填）[].item_id（必填）: string
- items（必填）[].flow_name（必填）: ['string', 'null']
- items（必填）[].flow_id（必填）: ['string', 'null']
- items（必填）[].process_name（必填）: ['string', 'null']
- items（必填）[].process_id（必填）: ['string', 'null']
- items（必填）[].provider_name（必填）: ['string', 'null']
- items（必填）[].provider_id（必填）: ['string', 'null']
- items（必填）[].geography_requested（必填）: ['string', 'null']
- items（必填）[].geography_selected（必填）: ['string', 'null']
- items（必填）[].selection_reason（必填）: string
- items（必填）[].candidates（必填）: array
- items（必填）[].candidates（必填）[]: string
</deliverable_lca-mapping>

<redo_policy>
可回溯的上游节点及其交付物：lca-bom（bom/bom.json）

允许回溯的判据：上游交付物有错误或缺失，且本节点无法从资料自行确定。

不满足判据的回溯请求一律 reject；符合判据才用 approve_redo_upstream。
</redo_policy>

中间文件写到 `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-mapping`。

<host_feedback>
目录 `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-mapping/feedback`（只读）：
- `/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122/workspace/runs/lca-mapping/feedback/round_2.md`
</host_feedback>

<rework>
只改下面这些问题，其他保持不变。

审核者送回，只改这些问题，其他保持不变：
- 位置：LCI/processes/3c9d5e7f-8a2b-4c1d-a0e3-2b4c6d8e9f05.json 第 41–48 行（P_FU 中 flow e87f039d-d9ce-4242-ac18-c9284cc80f3d、amount 6.9032e-4）；问题：F1b 的 HFC-134a 空气排放 exchange 被写成 isInput=true。query_descriptors(Flow,"Tetrafluoroethane") 显示 e87f039d 属 Elementary flows/Emission to air/unspecified（kg），是向环境排放的基本流，bom.json F1b 的 role 也要求为「空气排放/独立基本流」。方向错会把本次最大单项气候贡献建模为「取自空气的输入」，IPCC 2021 GWP100 表征通常不作用于基本流输入，直接破坏 R9/R17/R19。；应为：把该 exchange 改为 isInput=false（输出，amount 6.9032e-4、unit kg、flowProperty Mass、无 defaultProvider），逐文件复核其余 exchange 方向（其余已核正确），并同步 human_readable_mapping.md §2.2 措辞；修改后重跑 validate_providers_batch。
- 位置：mapping.json F1c 行（provider 6b6d649a）与 LCI/processes/3c9d5e7f-8a2b-4c1d-a0e3-2b4c6d8e9f04.json 中 hazardous waste 那条 exchange；human_readable_mapping.md §2.6、§3.3、§3.4；问题：F1c 断言「库内无 HFC-134a 专用焚烧/销毁活动」与工具证据矛盾：库内存在 treatment of used refrigerant R134a, final disposal | used refrigerant R134a | Cutoff, S（GLO, 25bb5d93-e026-4c55-9fe8-ac5561eff537，参考流 used refrigerant R134a c2156600，kg，is_input=true），另有 market for used refrigerant R134a（f9f172bb）与 reclamation（0c8e4a7b/232050a5）。inventory.md 要求「残余推进剂采用能体现含氟物质销毁的危险废物焚烧，记录服务覆盖的直接排放和处置负荷」，bom.md R11 亦标「含氟」，故该候选属必评估项；当前把「未表征 HFC-134a 销毁产物」当作不可避免的覆盖缺口，但库内存在可核实候选。；应为：用 get_process_details/get_flow_providers 正式评估 25bb5d93（取 treatment 而非 market，以保持与显式 T5 去重）。若采用：F1c 的 flow 改为 c2156600（used refrigerant R134a）、amount 0.01656768 kg、provider 25bb5d93；F2c 不得与之合并，须单列回危废焚烧 0.0000192 kg；同步 P_DIS exchange、mapping.json、§2.6 复算、§3.3/§3.4 覆盖说明。若不采用：删除错误断言，给出工具可核实的排除理由，并在 §3.3 保留「通用危废焚烧不表征含氟销毁产物」的缺口说明。
- 位置：workspace/runs/lca-mapping/validation_evidence.md §2；human_readable_mapping.md §3.5-3 与 §3.4-1；问题：两处写「41 个/41 对」，但按 LCI 全部背景 provider–flow 组合实为 42 对（我自行实跑返回 counts.pairs=42：P_INH 14 + P_SPC 1 + P_DIS 10 + P_DRUG 17），说明至少一对未入台账，「覆盖全部对」的结论缺依据。另外，「处置一律取 treatment 活动、不含收集运输」在现有工具下无法核实数据集内部输入（get_process_details 只暴露定量参考流），却被写成已核实事实。；应为：台账数量订正为 42 并在 LCI/mapping 定稿后重跑一次、留存完整回执（counts.pairs、逐对 output_flow_match、10 个 false 清单）；把「treatment 不含收集运输」标注为依 ecoinvent market/treatment 分工的推断（非本次数据集核实），并写入导入后必查项：核实这些 treatment 活动是否自带 freight 输入，以及 P_DIS 的废物输入→treatment provider 链接是否在 product system 中成立、处置负荷是否确实计入（若连不上，处置侧负荷会被静默丢弃）。
- 位置：mapping.json M02、M04（silicone product）与 M15（LDPE 胶带代理）的 selection_reason；问题：M02 称「库内无 waste silicone/seal/gasket 专用活动」，与工具结果不符：market for seal, natural rubber based（GLO, 9617b7ab-1452-4ce3-915b-e5276d2aa858，参考流 seal, natural rubber based 136f89b3，kg）与 seal production, natural rubber based（RoW 060f0a1b / DE 4d39d118）存在（gasket 确为 0 命中）。M15 只报「market for adhesive tape 0 命中」，未提及同库 market for sealing tape, aluminium/PE, 50 mm wide（66f6b76a，参考单位 m）。属候选证据不实/不完整，影响未知材质代理的可追溯性。；应为：删除错误断言并补齐候选证据：说明 M02/M04 继续用 silicone product 还是改用 seal, natural rubber based（制品功能更贴合，但材质为天然橡胶）及其偏差方向，并保持与处置侧 W07 口径一致或解释差异；M15 说明 sealing tape, aluminium/PE 因参考单位为长度且材质不符而不可直接用于 0.007739 g，而非仅报 0 命中。
- 位置：LCI/processes/3c9d5e7f-8a2b-4c1d-a0e3-2b4c6d8e9f01.json（P_DRUG description）；human_readable_mapping.md §1.2、§2.5；问题：写「20 项外部投入」，实测 P_DRUG 为 19 条输入 exchange（A 3 + B 3 + C 2 + D 2 + E 2 + R 3 + H 4）加 1 条输出定量参考，条数与实体不一致。；应为：统一改为 19 条，并确认 mapping.json、LCI 与 human_readable_mapping.md 三处描述与实际 exchange 数一致；同时在 §3.3 补注 bom.json 的 DR-H05 gap 曾要求「按化工厂设施代理并核对口径」，说明为何在不虚构量纲/规模的前提下无法建模。
</rework>
```
