# LCI 映射分流 · 04 executor

内容按已注入的 PCFBench triage agentic 英文口径；本技能只规定如何形成判断与交付。

1. **定题并找候选**：读 `<plan>` 的 MARKET；全量 picklist 在 knowledge `ecoinvent_picklist.jsonl`（评测挂载同名文件），勿在仓库根 `find`/`ls` 探测路径；优先 `search_ecoinvent` / `inspect_ecoinvent` 或直接读该 knowledge 文件。不查询 openLCA。ROOT 只解释对象。先解析题面**组成语义**再搜候选：题面 **or / 任选 / exchangeable** 等为**替代选择**（选一支即可代理，不要把未选分支当 A/B 缺口）；**and / 混合物 / 需同时出现的多组分** 为**共同组成**（单候选须合理代表整体或 B=yes）；**配方未公开、比例不明、proprietary blend 且未披露组分** 为**未知配方**（不得臆造固定配比或把未知身份当已证实复配）。**仅供人工判读的合成对照（非自动分类，虚构材料名）**：「fictive-X or fictive-Y (either)」→ 替代；「fictive-X and fictive-Y (both required)」→ 共同组成；「fictive-blend-Z, composition undisclosed」→ 未知配方。先找整个采购项用途与通用品类，再留至多 3 个逐字 `reference_product_name`。
2. **填写双轴**：A 按**整个 MARKET**（或已确认的替代分支）判断合理 direct match，逐候选在 reason 中标明 **explicit_cover / explicit_exclude / not_mentioned**（`inspect` 的简短 `product_information` 不能单独证明完整制造库存）。合理代理仍按原版 reasonable direct match 个案判断，不统一松紧。B 据题面与候选独立判断是否必须先拆子件/制成活动；**找不齐可映射拆分路径不能反证整体已覆盖**。判 B 不要求先完成下游分解映射方案。单一材质不免除加工检查。区分事实、活动名信息与推断。
3. **合成并存 checklist**：写 `workspace/runs/lci-triage-04/executor/checklist.json`：`axis_a={candidates, reasonable_direct_match, reason}`、`axis_b={must_decompose_first, reason}`。`axis_a.candidates` 是至多 3 个名称字符串的数组；两轴判断值为字符串 "yes"/"no"，reason 各一句依据。`decision_preview` 为裸布尔，仅 A=yes 且 B=no 为 true；无同名、配方精度差异或“均质商品”均不能单独决定结论。
4. **写产物并自查**：写 `artifacts/triage/triage.json`，`should_map` 与预览一致，`rationale` 各用一句覆盖 A/B；可选 `candidate_name` 须逐字来自 picklist，confidence 不作理由。检查候选、字段类型、两轴与结论一致后结束，不调用 submit。
5. **返工**：逐项回应 reviewer issues，同步 checklist 与产物；记录实质改动或不采纳的题面依据，不靠改措辞消除缺口。
