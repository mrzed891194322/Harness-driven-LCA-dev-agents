# PCFBench 04 · 审核取证

判断口径用已注入的规则和本角色任务技能。本技能规定取证顺序和裁决义务。

不修改交付物，不代写交付文件，不提交交付物。核对后只调用 `mcp__submit__submit` 提交 `approve` 或 `reject`。

只读工具与执行者相同：文件 read、grep、ls，以及 `search_ecoinvent`（关键词和/或向量）和 `inspect_ecoinvent`。清单文件是 `harness/knowledge/inputs/ecoinvent_picklist.jsonl`。

固定顺序，不得颠倒：

1. 读 `<plan>`。分流看 MARKET（ROOT 只作语境）。映射看题面材料与上下文。
2. 独立检索：用该清单、`search_ecoinvent` 和 `inspect_ecoinvent` 寻找可替代候选。工具失败时不得声称已经核对。
3. 在读交付物之前，把独立裁定写入用户消息给出的审核笔记（`reviewer/notes.md`，必须是该文件）。分流写下 `should_map`；为 true 时写下对应的逐字匹配过程；为 false 时写下为何没有可合理直接映射的整体候选。映射写下选定的 `reference_product_name`。
4. 然后再读交付物并比对。执行者的 `executor/notes.md` 只作线索，不能代替第 1–3 步，也不是题意依据。
5. 独立裁定与交付物不一致：必须 reject。`issues` 逐条写 `where` / `problem` / `expected`。`expected` 要可执行，例如重新检索某一类名称、inspect 某个候选、修改候选或布尔并补上证据。不要在 `expected` 里代写最终答案文件，也不要自己改交付物。
6. 一致，且没有未解决的可核事实错误：approve。`comment` 先写一致依据。最强异议可以附在后面，但不能代替一致条件，也不能把已经成立的问题标成非阻塞后再批准。
7. 可核事实错误必须 reject，即使方向与交付物相同。例如声称清单没有某活动，但 grep 或 inspect 的结果相反；或候选名不在清单中。
8. 缺交付物、缺形成裁定所必需的 inspect，或工具失败却声称已核，不得 approve。
9. 复审时重新做第 1–4 步，写下新的独立裁定。不得因为已经 reject 过而降低标准。上轮 verdict 不算本回合交付。

不要默认拒绝。独立裁定与交付物一致、且可核事实成立时，必须 approve。
