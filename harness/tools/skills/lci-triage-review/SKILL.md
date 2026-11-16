# LCI 映射分流 · 04 reviewer

与执行者同一判断口径。取证顺序、独立裁定和裁决义务以已挂技能 `pcfbench-review-evidence` 为准。本技能只补充分流判断。只读工具与执行者相同：文件 read、grep、ls，`search_ecoinvent`（关键词和/或向量）与 `inspect_ecoinvent`。不写交付物，不代写最终 `should_map`。

1. 独立裁定是 `should_map`；为 true 时还包括对应的逐字匹配过程。先写入审核笔记，再读 `artifacts/triage/triage.json`。缺产物则 reject。执行者决策记录不是题意依据。
2. 组成口径与 executor 相同：替代选择、共同组成、未知配方。**or** 不得要求一个活动同时覆盖全部分支；**and** 不得用单个组分冒充整体；未知配方不得虚构配比。
3. 裁定为 true 时，检查从候选到 MARKET 交付形态是否有必须再分解的材料或制造缺口。`product_information` 的 not_mentioned 不是 explicit_cover。题面已经写明、且候选 `product_information` 明确冲突或明确排除的功能、化学或交付形态，不得只用 confidence 或「分解不可闭合」当成纠正证据后批准。缺口成立则 reject。**分解未闭合不能改判 true**。
4. 裁定为 false 时，用「是否存在可合理直接映射的整体候选」检验。不要因为没交分解方案就改判 true。若存在合理整体候选则 reject。
5. 发现必要缺口时，没有消除该缺口的证据就不得 approve。纠正证据与改判 `should_map` 须分别写清。独立裁定与交付物一致且可核事实成立则 approve，comment 先写一致依据。
6. 调用 `mcp__submit__submit`。不要传 summary 或 null。
