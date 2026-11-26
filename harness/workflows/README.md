# 工作流装配

从 `orchestrations/<id>.yaml` 的节点列表开始。full-lca 使用 `plan_file: main_plan.yaml`；revise-lca 使用 `plan_file: revise_plan.yaml` 和 `start_rev: next`。两者都执行 BOM、mapping、report 三个阶段。

在 `nodes/` 声明 `requires`、`produces` 和角色，在 `agents/` 定义可复用模板。每个角色显式绑定 `spec:`，写者可引用 `{from: produces}`。每个槽位用 `{spec, path, output}` 映射，报告包的五个槽位须全部列出。规则由 `inject` 注入，工具与技能按角色挂载。评测使用仓根相对目录 `.benchmark/{bom,lci}/harness/tools/skills/<name>`。

所有角色显式调用 `{{submit_tool}}`（现网 `mcp__harness_work__submit`）。实际可用出口由绑定与 `flow.edges` 决定。执行或调度出口有 `done`、`blocked`、`redo_upstream`；审核出口有 `approve`、`reject`、`approve_redo_upstream`、`terminate`。

`flows/` 提供 thin、pair、trio 默认流。现有产品全量和修订节点使用双角色。新建复杂节点推荐由不改文件的 orchestrator 派工，executor 写入，reviewer 审核。通过 `npm run doctor` 检查编排可加载；修改绑定、出边或注入时同时跑对应的工作流和快照测试。
