# LCI 映射分流 · 04 executor

判断口径用已注入的 PCFBench triage 规则。本技能只规定怎么查清单、怎么写一份产物。决策记录按已挂技能 `pcfbench-executor-note` 写到执行者 `notes.md`。

1. 读 `<plan>` 的 MARKET。清单文件是 `harness/knowledge/inputs/ecoinvent_picklist.jsonl`。可用 `search_ecoinvent`（关键词和/或实时向量查询）与 `inspect_ecoinvent`，也可直接读该文件。不查询 openLCA。ROOT 只解释对象。
2. 先分清题面组成。**or / 任选 / exchangeable** 是**替代选择**（一支即可合理代理，未选分支不是缺口）。**and / 混合物 / 须同时存在的多组分** 是**共同组成**（一个候选必须能合理代表整个采购项，否则继续分解）。**配方未公开、比例不明、proprietary blend 且未披露组分** 是**未知配方**（不得臆造配比，也不得把未知身份当成已证实的复配）。仅供人工判读的虚构对照：「fictive-X or fictive-Y (either)」→ 替代选择；「fictive-X and fictive-Y (both required)」→ 共同组成；「fictive-blend-Z, composition undisclosed」→ 未知配方。
3. 采购粒度看整个 MARKET。允许合理的整体代理。找不到一个活动覆盖全部零件，本身不等于必须分解；拆分路径找不齐，也不等于整体已经被覆盖。`inspect` 的简短 `product_information` 里 **not_mentioned** 不是 **explicit_cover**，也不能单独证明完整制造库存。
4. 写产物前在决策记录中记下：组成类型、拟写入的 `should_map`、为 true 时的候选逐字名、对该候选的 inspect 要点、至少一名曾考虑的替代（或检索后没有更贴名称时的检索式）。记录不是交付物。
5. 只写 `artifacts/triage/triage.json`（`should_map`、`rationale`；可选 `confidence`、`candidate_name`）。`candidate_name` 必须是 picklist 里的逐字名称。不要另写配额清单，不要调用 submit。写完后结束本回合。
6. 返工时按 `<rework>` 修改产物本身，并改决策记录里被点名的部分。不要靠改措辞把必要缺口说成已覆盖。
