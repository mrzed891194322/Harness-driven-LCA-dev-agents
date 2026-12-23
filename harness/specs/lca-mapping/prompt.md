# 背景数据映射、模型构建与验证

为 BOM 中需要建模的活动选择背景数据并建立可导入 LCI，完成所有需要改变模型的必做情景。本阶段负责导入并验证，不执行 LCIA 计算。首次访问 IPC 调 health_check。

## 方法

**M1 承接需求。** 对照上游数量基准，可用行内 `source_trace.based_on_bom_items` 和 `exchange_conversion` 记录来源和换算。mapping JSON 的 items 每行对应 BOM item_id，包含选用 Flow / Process / Provider 的名称与 UUID、请求/实际地域、中文 selection_reason 和候选摘要。每行 disposition 取 linked（直接建模）、aggregated（负荷已由聚合交换承接）或 excluded（有依据地排除）。前两类写实际承接交换的 flow_id，指定 provider_id 时须与该交换 defaultProvider 一致。逐项在 selection_reason 说明承接或排除依据。每个 BOM item_id 有且仅有一条映射；一条行涉及多个情景或 exchange 的对应关系写在 Markdown，不用复制 item_id 破坏覆盖关系。

**M2 检索与比选。** 使用 control_openlca 的 `query_descriptors` 等查询，按功能、参考产品、单位、技术和系统模型筛选，再比较地域与质量。在 `candidates` 保留候选，可用 `search_evidence` 记录实际查询词、工具及结果定位。

**M3 选定并说明取舍。** 以 `selection_reason` 说明选择，可将候选 UUID 或名称写入 `based_on_candidate`，用 `data_nature`、`representativeness_gap` 和有实据的 `citation` 说明适配情况。新建前景实体的名称和 UUID 明确标为本次创建；背景实体须正式查询。仅作范围记录或计划已允许排除的行，在 selection_reason 明说“不计入模型”及依据，不适用的实体字段可留空，不虚构 Provider。实际计入聚合过程的行须指出负荷承接关系。

**M4 建模与预检。** 写入 LCI 目录 `workspace/artifacts/mapping/LCI/`（修订时宿主会给出本轮路径）。可用 `dataset` 记录数据集标识及实际承载该 UUID 的相对文件路径。最终用 `validate_providers_batch` 核对供应商链；只有真实验证结果才支持 `provider_validated`。LCI 目录保持 flows/、processes/、product_systems/ 中一文件一实体的 JSON-LD，以及 LCI 根目录的 `human_readable_mapping.md`。背景实体不作为 LCI 实体文件提交，只在前景过程的交换里引用其 UUID。

JSON-LD 保持现有导入契约：exchange 显式布尔 isInput；每个 Process 恰好一个 isQuantitativeReference=true 的定量参考交换（普通产品为输出，废物处理以废物流为参考时为输入）；需要供应过程的前景输入给 defaultProvider；Product System 的 refProcess 指向前景过程，expectedProcessIds 列明预期前景过程且包含 refProcess，使用 linkingMode=auto、preferDefaultProviders=true，不用 processLinks 预置待导入拓扑，不使用 input / quantitativeReference 别名；auto 模式不要写残缺 refExchange（仅 @type/@id、无 internalId），交给宿主/importer 从自动链接结果填参考流；若显式写 refExchange 则必须带可用 internalId。无法用当前导入契约表达的必做模型如实报告能力缺口，不改工具绕过。

`human_readable_mapping.md` 必须包含：

1. **情景与需求对应**：每个必做情景的 Product System、参考过程/流、本次创建的实体及其对应要求。不同模型情景用不同 Product System；灵敏度所需的模型变体也在本阶段建好并审核。
2. **数量换算链**：源数据和 BOM item_id → exchange 数量/单位 → 定量参考输出 → 实现功能单位所需的参考流数量/单位 → 计算节点应使用的 amount。同步 JSON-LD、mapping 描述及此说明，不能只改一处目标量。
3. **适配与覆盖**：候选查询证据、选用依据和代表性缺口；聚合/背景活动、计划允许排除项和未解决项；市场与显式运输、原料与加工、聚合与分步过程、回收信用的重复计算核查及依据。

示例 UUID 仅展示结构，不能当作查询结果。

## M5 导入与验证

1. `preflight_import_lci`：`lci_dir` = `workspace/artifacts/mapping/LCI`，`operation_dir` = 你自己的 runs 目录下的 `import-operations`（`workspace/runs/<工作流 id>/<节点 id>/<你的 agent id>/import-operations`，如 `workspace/runs/full-lca/lca-mapping/mapper/import-operations`），`scope_id` 用本次运行固定值。
2. `import_lci`（稳定 `request_id` + 本次 `preflight_id`）。超时用 `get_import_operation` 查询，不盲目重导；`partial_failure` 时 `import_lci(resume_operation_id=...)`。模型或范围变化必须停止。
3. 导入后用 `get_model_graph` 核对每个 Product System、新建前景实体及连接，expected_process_ids 传该系统的完整 expectedProcessIds；按需回读参考过程与流，核实数量基准。逐情景在 mapping/model-validation.json 登记实际读回的系统 UUID、参考过程与流、参考单位、实现功能单位的 amount 及连接核验依据。后续计算以此为准，图不完整时须补查。未导入、断链、参考单位或换算无法确认均不得提交。

model-validation.json 顶层为 systems 数组。每行填写 case、scenario、product_system（UUID）、reference_process（UUID）、reference_flow（UUID）、unit、amount、evidence（参考流读回和数量换算依据）及 graph。graph 从本次 get_model_graph 返回原样摘录 schema、status、product_system、expected_process_ids、timestamp、truncated、total_nodes、total_edges、broken_links_total、disconnected_nodes_total、missing_expected_nodes_total。status 必须为 success，三类问题总数均为 0。truncated 为 true 时以完整计数判定，不能把局部图当作全图。逐字沿用 BOM 的 case 和 scenario。情景、系统均不可重复或漏列。每个系统只列一次。它是交接台账，不是待导入的 JSON-LD 实体，与 LCI 目录同级存放，不能放进 LCI 内。改模须重新验证。

## 验收

- 每个 BOM item_id 的处理可追溯，功能适配、代表性、负荷覆盖和排除有依据，无关键未解决的错配或重复计算。
- 所有必做模型情景齐全；数量换算链完整、可复算且与实际实体一致，不能把 targetAmount 文字当作计算依据的全部。
- 背景实体有正式证据，新建前景 UUID 稳定一致；Provider–Flow 关系验证针对最终模型，后续修改后刷新失效证据。导入前：LCI 和 mapping 定稿后，对最终模型调用一次 `validate_providers_batch` 覆盖全部背景 provider/flow 对；这之后不要再改 LCI 或 mapping，改了就必须重新验证。
- 已读回并核对模型；不改已审的上游 BOM/计划。


## 交付物（本节点产出目录 `workspace/artifacts/mapping/`）

- `mapping.json`：符合 `workspace/input/specs/lca-mapping/template/mapping.schema.json`（宿主做 schema 检查）。
- `model-validation.json`：M5 的逐情景读回校验记录。
- `LCI/`：JSON-LD 实体目录（flows/、processes/、product_systems/）及 `LCI/human_readable_mapping.md`。

上游 BOM 在 `workspace/artifacts/bom/`（只读）。查询结果带 `project_scope`：只有 `background` 能当 provider 证据；`uncategorized` 和非本 run 的 `project` 实体都不能。本节点关键输入或能力不足时提交 `blocked`；需要修改已审上游 BOM/计划时按契约提交 `redo_upstream` 并定位问题。
