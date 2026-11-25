# LCI 映射分流 · 04 reviewer

与执行者同一判断口径。取证顺序、独立裁定和裁决义务以已挂技能 `pcfbench-review-evidence` 为准。本技能只补充分流判断。只读工具与执行者相同：文件 read、grep、ls，`search_ecoinvent`（关键词和/或向量）、`inspect_ecoinvent`，以及只读 `check_picklist`。不写交付物，不代写最终 `should_map`。文件写入只限审核笔记和 submit。

1. 独立裁定是 `should_map`；为 true 时还包括对应的逐字匹配过程。先写入审核笔记，再读 `artifacts/triage/triage.json`。缺产物则 reject。执行者决策记录不是题意依据。
2. 组成口径与 executor 相同，顺序也相同：先组成类型，再整个采购项的最贴候选，再定义性属性对照，再裁定。替代选择里，被点名的一支在清单中有同一物质活动即可；不得把 or 收成共同组成，不得因未覆盖其余分支 reject。出现 or 不是 true。找不到专名也不是 false 的充分理由。and 不得用单个组分冒充整体。未知配方不得虚构配比。
3. 属性对照与 executor 相同：covered、not_mentioned、explicit_conflict 分开写。not_mentioned 不是 explicit_cover，单独也不构成 false。规格免责只在同一化学本体、同一相态、同一制造阶段内的合理范围：等级、牌号、尺寸、产地、食品级、纯度。干湿相态、浓度跨工艺、实质加工缺口、多功能总成的整体覆盖都要核查，不能免责。不要把所有外购复杂品一律判 false。只有「候选只覆盖同一成品的一部分材料或工序」或「封闭成员名单排除了题面点名的物质」才因这两类结构问题排除该候选。公共电网只写国家或地区，不等于专属低碳发电采购，也不拆电源结构；题面点名特定技术或来源时才要求来源身份一致。单一采购且配方未知的助剂，只有清单证据支持时才考虑同族或通用代理；无法定量拆解本身不是 true；不能因为存在宽泛的有机化学品活动就把任意采购判为 true。物理分包的套件不是单一商品。不能只用 confidence 或「分解不可闭合」维持 true。**分解未闭合不能改判 true**。
4. `should_map` 为 true 时核对整体覆盖和加工或相态缺口。为 false 时核对是否仍有可合理采用的整体或通用代理；替代选择中已经存在的那一支就是整体候选。只有证实规则违例才 reject。另一条也可接受的代理不是返工理由。不要因为没交分解方案就改判 true。
5. 没有未解决的可核事实错误则 approve，comment 先写依据。证实规则违例则 reject，`issues` 写 `where` / `problem` / `expected`。审核笔记里的名称与交付名称不同，本身不是返工理由。`check_picklist` 的风险是待核实，不要求 reject。不要为了多找出缺口而 reject。不要默认拒绝。
6. 调用 `mcp__harness_work__submit`。不要传 summary 或 null。
