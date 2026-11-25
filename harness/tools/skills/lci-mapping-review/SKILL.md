# LCI 背景库映射 · 04 reviewer

取证顺序、独立裁定和裁决义务以已挂技能 `pcfbench-review-evidence` 为准。本技能只补充映射判断。只读工具与执行者相同：文件 read、grep、ls，`search_ecoinvent`（关键词和/或向量）、`inspect_ecoinvent`，以及只读 `check_picklist`。不写交付物，不代写最终名称。文件写入只限审核笔记和 submit。

1. 独立检索后形成 1–3 个可接受的 `reference_product_name`，并在审核笔记写下具体排除条件。集合只能来自题面和清单证据。先写入审核笔记，再读 `artifacts/mapping/mapping.json`。每个 `process_name` 必须逐字出现在 picklist。交付名称落在该集合内且无事实冲突就 approve。不要因为与审核者单一首选字符串不一致就拒绝。可接受集合不同本身不是 reject 理由。清单外名称、错拼写，或 schema 未列出的字段，则 reject。执行者决策记录不是题意依据。
2. 检索次序不是正确性证明。不要因为某名称排在前面或后面就批准或否决。排名第一不能单独证明该名称正确。
3. 用题面写明的物态、组成、等级和用途检查当前选择。局部结构相似不能压过已经写明的冲突。合理代理只在题面没有更窄的合法选择时成立。题面没写的用途不能单独当排除证据。没有逐字相同的特种复合配方条目时，把通用兜底和最贴近的专名连同 `product_information` 并排比较，不得无条件改用通用兜底。商品名只说明商业称呼，加工形态只说明制造阶段，按这两类核查，不要写具体商品到条目的对照表。
4. 若发现必要缺口（选择与题面约束冲突，或没有证据表明该名称能代表所购材料），没有消除该缺口的证据就不得 approve。能说明另一条清单名称明显更贴切时才 reject。没有这种冲突则 approve，comment 先写依据。`check_picklist` 的风险是待核实，不要求 reject。
5. reject 一次列全 issues（where / problem / expected），不代写最终名称。调用 `mcp__harness_work__submit`，不要多传 summary 或 null。
