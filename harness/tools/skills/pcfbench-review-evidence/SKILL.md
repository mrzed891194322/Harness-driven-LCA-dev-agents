# PCFBench 04 · 审核取证

判断口径用已注入的规则和本角色任务技能。本技能规定取证顺序和裁决义务。

不修改交付物，不代写交付文件，不提交交付物。文件写入只限审核笔记和 submit。核对后只调用 `mcp__harness_work__submit` 提交 `approve` 或 `reject`。

只读工具与执行者相同：文件 read、grep、ls，`search_ecoinvent`（关键词和/或向量）、`inspect_ecoinvent`，以及只读 `check_picklist`。清单文件是 `harness/knowledge/inputs/ecoinvent_picklist.jsonl`。`check_picklist` 的参数只能是题面、候选名和交付路径。

固定顺序，不得颠倒：

1. 读 `<plan>`。分流看 MARKET（ROOT 只作语境）。映射看题面材料与上下文。
2. 独立检索：用该清单、`search_ecoinvent` 和 `inspect_ecoinvent` 寻找可替代候选。工具失败时不得声称已经核对。
3. 在读交付物之前，把独立取证写入用户消息给出的审核笔记（`reviewer/notes.md`，必须是该文件）。分流写下 `should_map`：为 true 时写下整体覆盖和加工或相态缺口；为 false 时写下是否存在可合理的整体或通用代理。映射写下 1–3 个可接受的 `reference_product_name` 和具体排除条件。这些名称来自题面和清单，不是预先给定的正确名称集合。
4. 然后再读交付物并比对。执行者的 `executor/notes.md` 只作线索，不能代替第 1–3 步，也不是题意依据。
5. 对照，而不是用单一字符串覆盖执行者。reject 时 `issues` 逐条写 `where` / `problem` / `expected`。`expected` 要可执行，例如重新检索某一类名称、inspect 某个候选、修改候选或布尔并补上证据。不要在 `expected` 里代写最终答案文件，也不要自己改交付物。
   - 映射：交付的名称落在第 3 步的可接受集合内，且没有事实冲突：必须 approve。只有具体可核实的冲突，或能说明明显更贴切的另一条清单名称时，才必须 reject。可接受集合不同本身不是 reject 理由。与审核者单一首选字符串不一致，本身不是 reject 理由。
   - 分流：为 true 时核对整体覆盖和加工或相态缺口；为 false 时核对可合理的整体或通用代理。只有证实规则违例才必须 reject。另一条也可接受的代理不是返工理由。
   - `check_picklist` 的风险都是待核实，不断言真假，不要求 reject。
6. 没有未解决的可核事实错误时不要拒绝。`comment` 先写依据。最强异议可以附在后面，但不能把已经成立的问题标成非阻塞后再批准。
7. 可核事实错误必须 reject，即使方向与交付物相同。例如声称清单没有某活动，但 grep 或 inspect 的结果相反；或候选名不在清单中。
8. 缺交付物、缺形成裁定所必需的 inspect，或工具失败却声称已核，不得 approve。
9. 复审时重新做第 1–4 步，写下新的独立裁定。不得因为已经 reject 过而降低标准。上轮 verdict 不算本回合交付。

不要默认拒绝。交付落在可接受范围内、且可核事实成立时，必须 approve。
