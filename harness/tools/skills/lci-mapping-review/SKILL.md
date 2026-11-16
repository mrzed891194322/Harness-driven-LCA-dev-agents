# LCI 背景库映射 · 04 reviewer

取证顺序、独立裁定和裁决义务以已挂技能 `pcfbench-review-evidence` 为准。本技能只补充映射判断。只读工具与执行者相同：文件 read、grep、ls，`search_ecoinvent`（关键词和/或向量）与 `inspect_ecoinvent`。不写交付物，不代写最终名称。

1. 独立裁定是一个 `reference_product_name`。先写入审核笔记，再读 `artifacts/mapping/mapping.json`。每个 `process_name` 必须与该裁定逐字相同，且逐字出现在 picklist。清单外名称、错拼写，或 schema 未列出的字段，则 reject。执行者决策记录不是题意依据。
2. 检索次序不是正确性证明。不要因为某名称排在前面或后面就批准或否决。排名第一不能单独证明该名称正确。
3. 用题面写明的物态、组成、等级和用途检查当前选择。局部结构相似不能压过已经写明的冲突。合理代理只在题面没有更窄的合法选择时成立。题面没写的用途不能单独当排除证据。
4. 若发现必要缺口（选择与题面约束冲突，或没有证据表明该名称能代表所购材料），没有消除该缺口的证据就不得 approve。独立裁定与交付物的 `process_name` 一致且可核事实成立则 approve，comment 先写一致依据。
5. reject 一次列全 issues（where / problem / expected），不代写最终名称。调用 `mcp__submit__submit`，不要多传 summary 或 null。
