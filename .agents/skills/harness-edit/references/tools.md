# 注册工具与技能

在 `harness/tools/mcp/<id>/v5.yaml` 声明 id、contract_version、command 与 args。按实际能力列 readonly_tools、write_tools、deny_tools、lifecycle_tools；binding、host_env 与 requires 分别描述绑定来源、宿主传入环境与启动前置条件。参考现网 harness_work、control_openlca，复用 `harness/tools/shared/`。评测另有 bom_claims_check、pcfbench_ecoinvent、pcfbench_picklist_check。

harness_work 的 spec_inspect / spec_validate 是只读工具，spec_scaffold / spec_render 按权限写入，submit 是交卷工具。审核与中间结果角色只获本轮允许的工具和目录。产品技能短名解析到 `harness/tools/skills/<name>/SKILL.md`；评测节点用 `.benchmark/{bom,lci}/harness/tools/skills/<name>`。挂载具体技能目录后，用注入文档核对实际路径与只读范围。
