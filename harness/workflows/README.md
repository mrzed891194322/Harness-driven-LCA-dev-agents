# 工作流包

每个子目录是一个自包含的工作流包（harness-arch-v6）：

```
<id>/workflow.yaml                     # id、title、plan_file、start_rev、max_redos、nodes
<id>/nodes/<node>/node.yaml            # requires、produces{spec,slots}、inject、redo、budget、orchestrator、agents
<id>/nodes/<node>/agents/<agent>.yaml  # kind、prompt、model、tools、allow、writes、access …
```

- 每个节点 1 个编排者（kind `orchestrator`，统一提示词，不写 prompt）+ ≥1 个子 agent（`worker` / `reviewer`）；系统工具为 `mcp__harness_control__send` / `deliver` / `node_status`。
- full-lca：`plan_file: main_plan.yaml`、`start_rev: zero`；revise-lca：`plan_file: revise_plan.yaml`、`start_rev: zero`。两者都执行 BOM、mapping、report 三个节点。
- bom：仅 `lca-bom`；bom-lci：`lca-bom` → `lca-mapping`。计划页「加载预设工作流」白名单含 full-lca / bom / bom-lci。
- 运行目录 `workspace/runs/<workflow>/<node>[@revN]/<agent>/`；模型键 `{workflow}/{node}.{agent}`。
- 新建或修改用 `.agents/skills/harness-edit`（从模板复制到暂存位置，lint 通过后才保存）。改完跑 `npm run doctor` 与 `python src/scripts/dev/lint_workflow_packages.py`，以及工作流与快照测试。
