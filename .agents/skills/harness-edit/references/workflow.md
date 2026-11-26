# 工作流与角色

`harness/workflows/orchestrations/` 选择节点、预算与 `plan_file`（main_plan.yaml / revise_plan.yaml）。`nodes/` 声明 requires、produces 和 agents；为同一规格的全部槽位列出 `{spec, path, output}`。角色模板在 `agents/`，用 `spec: {from: produces}` 或具体包路径绑定。每个角色用 `{{submit_tool}}`（现网 `mcp__harness_work__submit`）交卷。

从 `flows/default-{thin,pair,trio}.yaml` 选择拓扑。复杂节点默认用 orchestrator 派工、executor 写产物、reviewer 审核；薄档可以只有 executor，现有全量/修订用 pair。显式 flow 须与各角色出口相交，返工边应有预算。

加一个只交中间结果的助手：① 新建 results 形态包，规定结果路径与出口。② 新建显式绑定该包的 agent 并挂进节点。③ 增加 `assign_<角色>` 派工边及助手 report/blocked 返回边和预算；不要让助手直达终态或获得其他角色的结果根。
