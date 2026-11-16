# LCI 映射分流 · 04 executor

判断口径用已注入的 PCFBench triage 规则。本技能只规定怎么查清单、怎么写一份产物。决策记录按已挂技能 `pcfbench-executor-note` 写到执行者 `notes.md`。

1. 读 `<plan>` 的 MARKET。清单文件是 `harness/knowledge/inputs/ecoinvent_picklist.jsonl`。可用 `search_ecoinvent`（关键词和/或实时向量查询）与 `inspect_ecoinvent`，也可直接读该文件。不查询 openLCA。ROOT 只解释对象。
2. 先分清题面组成，再找候选。**or / 任选 / exchangeable / and/or** 是**替代选择**（被点名的一支在清单里有同一物质活动，即可代表整个采购项；未选分支不是缺口；出现 or 本身不是 true；找不到专名也不能单独因此判 false）。**and / 混合物 / 须同时存在的多组分** 是**共同组成**（一个候选必须能合理代表整个采购项，否则继续分解）。**配方未公开、比例不明、proprietary blend 且未披露组分** 是**未知配方**（不得臆造配比，也不得把未知身份当成已证实的复配）。仅供人工判读的虚构对照：「fictive-X or fictive-Y (either)」→ 替代选择；「fictive-X and fictive-Y (both required)」→ 共同组成；「fictive-blend-Z, composition undisclosed」→ 未知配方。
3. 采购粒度看整个 MARKET。先找代表整个采购项的最贴候选，不要先把共同组成拆成单个组分。允许合理的整体代理。找不到一个活动覆盖全部零件，本身不等于必须分解；拆分路径找不齐，也不等于整体已经被覆盖。
4. 写产物前，在决策记录里逐项对照题面写明的定义性属性与候选 `product_information`：物质身份、交付的是哪一类东西、组成类型、双方都写明的再生/原生对立、多个功能部件是否同一件成品。每项只标 covered、not_mentioned 或 explicit_conflict。not_mentioned 不是 explicit_cover，也不能单独否决。浓度、牌号、尺寸、产地、食品级、纯度，在候选没有定义成另一种物质时不是冲突。题面把多个功能部件写成同一件成品，而候选只定义了其中一部分材料或工序时，该候选不是直接匹配；候选若自称这类成品、只是没写某个内部零件，标 not_mentioned。耗用该商品的下游设备不是功能部件。候选若给出它所代表物质的封闭名单，且题面点名的物质都不在名单里，该候选不是直接匹配；一种产品的原料配方不是封闭名单。化学类别、等级或用途差异只记录，不能单独把 `should_map` 改成 false；电力或热若把来源构成写成采购项身份、且候选没有声称该来源，这条不阻止 false。对照之后再写组成类型、`should_map`、为 true 时的候选逐字名、inspect 要点、至少一名曾考虑的替代（或检索后没有更贴名称时的检索式）。记录不是交付物。
5. 只写 `artifacts/triage/triage.json`（`should_map`、`rationale`；可选 `confidence`、`candidate_name`）。`candidate_name` 必须是 picklist 里的逐字名称。不要另写配额清单，不要调用 submit。写完后结束本回合。
6. 返工时按 `<rework>` 修改产物本身，并改决策记录里被点名的部分。不要靠改措辞把必要缺口说成已覆盖。
