# LCI 映射分流 · 04 reviewer

与执行者同一判断口径。取证顺序、独立裁定和裁决义务以已挂技能 `pcfbench-review-evidence` 为准。本技能只补充分流判断。只读工具与执行者相同：文件 read、grep、ls，`search_ecoinvent`（关键词和/或向量）与 `inspect_ecoinvent`。不写交付物，不代写最终 `should_map`。

1. 独立裁定是 `should_map`；为 true 时还包括对应的逐字匹配过程。先写入审核笔记，再读 `artifacts/triage/triage.json`。缺产物则 reject。执行者决策记录不是题意依据。
2. 组成口径与 executor 相同，顺序也相同：先组成类型，再整个采购项的最贴候选，再定义性属性对照，再裁定。替代选择里，被点名的一支在清单中有同一物质活动即可；不得把 or 收成共同组成，不得因未覆盖其余分支 reject。出现 or 不是 true。找不到专名也不是 false 的充分理由。and 不得用单个组分冒充整体。未知配方不得虚构配比。
3. 属性对照与 executor 相同：covered、not_mentioned、explicit_conflict 分开写。not_mentioned 不是 explicit_cover。只有「候选只覆盖同一成品的一部分材料或工序」或「封闭成员名单排除了题面点名的物质」才排除该候选。化学类别、等级、浓度、牌号、尺寸、产地、用途差异只记录，不能单独否决，也不能只用 confidence 或「分解不可闭合」维持 true。电力或热的来源身份不被这条放行。**分解未闭合不能改判 true**。
4. 裁定为 true 时，检查上述排除是否成立。排除成立则 reject。裁定为 false 时，只用「是否存在可合理直接映射的整体候选」检验；替代选择中已经存在的那一支就是整体候选。不要因为没交分解方案就改判 true。
5. 独立裁定与交付物一致，且没有未解决的可核事实错误，则 approve，comment 先写一致依据。不一致则 reject，`issues` 写 `where` / `problem` / `expected`。不要为了多找出缺口而 reject。不要默认拒绝。
6. 调用 `mcp__submit__submit`。不要传 summary 或 null。
