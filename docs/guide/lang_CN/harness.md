# 配置一次 LCA 工作流

从要改变的东西选择入口。面板的 `/harness` 页可查看当前装配；编辑源文件后用 `npm run doctor` 检查加载与系统提示词渲染。

| 目录 | 用途 |
| --- | --- |
| `harness/plan-templates/` | 定义计划表单。保存后计划在 `workspace/artifacts/plan/main_plan.yaml` 或 `revise_plan.yaml`。 |
| `harness/knowledge/` | 通用资料在 `inputs/`；专用资料上传到 `uploads/bom/` 或 `uploads/lci/`，开跑时复制到对应产物的 references 目录。 |
| `harness/rules/` | global、lca、delivery 规则向角色说明作业要求和判断依据。 |
| `harness/specs/` | 规格包定义回执出口、产物槽位、检查与确定性渲染。 |
| `harness/tools/` | mcp 下的服务声明工具和权限，shared 提供共用实现，skills 放产品技能。 |
| `harness/workflows/` | 编排引用节点，节点引用角色模板、规则、工具和技能。 |

`src/backend/workflow/config.py` 加载 YAML，宿主按节点输入、角色绑定及出边确定本轮契约。`inject.py` 生成提示词，`access.py` 计算允许访问的路径，`pi_driver.py` 将它们交给同一轮 Pi 会话。所有角色用 `mcp__harness_work__submit` 交卷；`node_graph.py` 复检并沿出边推进。需要定位单轮输入时，查看 `workspace/audit/runs/<run_id>/sessions/<leaf>/injection.md`。

现有全量和修订节点均为 executor + reviewer。为复杂任务新建节点时推荐增加 orchestrator；简单任务可选单 executor。评测专用技能通过仓根相对路径挂在各自的 .benchmark 工作流。见 [工作流设计](../../architecture/WORKFLOW_DESIGN.md)。
