# 配置一次 LCA 工作流

从要改变的东西选择入口。面板的 `/harness` 页可查看当前装配；编辑源文件后用 `npm run doctor` 检查加载与系统提示词渲染。

| 目录 | 用途 |
| --- | --- |
| `harness/plan-templates/` | 定义计划表单。保存后计划在 `workspace/artifacts/plan/main_plan.yaml` 或 `revise_plan.yaml`。 |
| `harness/knowledge/` | 通用资料在 `inputs/`；专用资料上传到 `uploads/bom/` 或 `uploads/lci/`，开跑时复制到对应产物的 references 目录。 |
| `harness/rules/` | global、lca、delivery 规则向角色说明作业要求和判断依据。 |
| `harness/specs/` | 产物规格包定义产物槽位、检查与确定性渲染；`message` 规格定义节点内消息与编排者 / 子 agent 统一提示词。 |
| `harness/tools/` | `harness_control` 是系统工具 server；其余每个子目录是一个工具包（MCP 服务、权限分类、技能），`shared` 提供共用实现。 |
| `harness/workflows/` | 每个子目录是一个工作流包：`workflow.yaml` → `nodes/<node>/node.yaml` → `nodes/<node>/agents/<agent>.yaml`。 |

`src/backend/workflow/config.py` 加载 YAML，宿主按节点输入、产物规格与 agent kind 确定本轮契约。`inject.py` 生成提示词，`access.py` 计算允许访问的路径，`pi_driver.py` 将它们交给同一轮 Pi 会话。子 agent 用 `mcp__harness_control__send` 回报编排者，编排者用 `mcp__harness_control__deliver` 结束节点；`node_graph.py` 复检产物并推进。需要定位单轮输入时，查看 `workspace/audit/runs/<run_id>/sessions/<leaf>/injection.md`。

每个节点由 1 个编排者 + ≥1 个子 agent 组成；现有全量和修订节点为编排者 + 写者 + 审核者。新建或修改工具包 / 工作流包用 `.agents/skills/harness-edit` 技能。见 [工作流设计](../../architecture/WORKFLOW_DESIGN.md)。
