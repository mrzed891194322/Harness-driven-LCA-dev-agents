# PCFBench 04 · 执行者决策记录

判断口径用已注入的规则和本角色任务技能。本技能只规定决策记录怎么写。

1. 写交付物之前，把决策记录写到用户消息给出的中间目录下的 `executor/notes.md`（必须是该文件；不要把 `executor` 目录覆盖成文件）。
2. 记录只是线索，不是交付物，也不是配额清单。不要另写配额清单文件。
3. 至少写下：考虑过的候选；证据（`inspect_ecoinvent` 的要点，以及用过的检索式）；为何选定或为何不选。任务技能点名的字段写在同一份笔记里。分流要写组成类型、`should_map`、为 true 时的候选逐字名。映射要写选定的 `reference_product_name`（交付物里的 `process_name` 必须与它逐字相同）以及最强未选候选。
4. 清单文件是 `harness/knowledge/inputs/ecoinvent_picklist.jsonl`。可用 `search_ecoinvent`（关键词和/或向量）与 `inspect_ecoinvent`，也可 read / grep 该文件。可调用只读 `check_picklist`，参数只有题面、候选名和交付路径；它的风险是待核实，不决定结论。
5. 返工时按 `<rework>` 修改交付物里被点名的内容，并改笔记里被 issues 点到的部分。不要只改措辞把缺口说成已覆盖。
