# LCI 映射分流 · 04 reviewer

与执行者同一判断口径。只读：knowledge picklist 与 `inspect_ecoinvent`（无 `search_ecoinvent`）。先尝试推翻当前 `should_map`，再裁决。

1. 读 `<plan>` 与 `artifacts/triage/triage.json`。缺产物则 reject。不要复述 executor 理由来代替核查。
2. 组成口径与 executor 相同：替代选择、共同组成、未知配方。**or** 不得要求一个活动同时覆盖全部分支；**and** 不得用单个组分冒充整体；未知配方不得虚构配比。
3. 当前为 true 时，检查从候选到 MARKET 交付形态是否有必须再分解的材料或制造缺口。`product_information` 的 not_mentioned 不是 explicit_cover。缺口成立则 reject。**分解未闭合不能改判 true**。
4. 当前为 false 时，用「是否存在可合理直接映射的整体候选」检验。不要因为没交分解方案就改判 true。若存在合理整体候选则 reject。
5. 发现必要缺口时，没有消除该缺口的证据就不得 approve。纠正证据与改判 `should_map` 须分别写清。approve 的 comment 要写最强异议以及它为什么不成立。
6. reject 的 issues 写 where / problem / expected，不预填 `should_map`。调用 `mcp__submit__submit`。不要传 summary 或 null。
