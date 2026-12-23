# 标准 LCA 工作流

控制面板提供一个工作流 [full-lca](full-lca/workflow.yaml)。启动前由用户填写研究设计，可用[研究计划模板](../plan-templates/full-lifecycle.md)，也可上传自定义 Markdown。启动时将提交的正文固定为 `workspace/input/plan/main_plan.md`。用户计划和附件是四个节点共同的只读输入。

## 交付与校验

下表路径相对 `workspace/artifacts/`。每个节点由编排者派工，执行者写本节点的文件，审核者只读。验收以各自的 spec、JSON Schema、文件检查和审核意见为准。

| 节点及规格 | 交付 | 阻断检查举例 | 审核重点 |
| --- | --- | --- | --- |
| [前景清单](../specs/lca-bom/spec.yaml) | `bom/bom.json`、`bom/bom.md` | 条目 ID 唯一，数量与单位、已知零和缺口一致，每个情景可定位条目，台账无漏项 | 核对计划要求、边界、原始计量基准、平衡与换算依据 |
| [背景数据映射、模型构建与验证](../specs/lca-mapping/spec.yaml) | `mapping/mapping.json`、`mapping/LCI/`、`mapping/model-validation.json` | 映射逐项对应清单，建模行能定位交换，产品系统、参考过程、定量参考流及情景与台账一致 | 核实候选适用性、地域和技术代表性、排除依据、读回图与换算链 |
| [计算、结果解释与质量评价](../specs/lca-analysis/spec.yaml) | `report/calculation-plan.json`、`report/raw/`、`report/results.json`、`report/analysis.json` | 台账与计算数量相同，计划和调用设置匹配，原始结果成功且资源已释放，指标、单位、差值和解释证据一致 | 确认方法选择、比较的功能等价性、完整性、一致性、敏感性及不确定性讨论 |
| [报告生成与交付](../specs/lca-report/spec.yaml) | `report/lca_report.json`、`report/lca_report.md` | 逐情景核对参考流、计算量、证据和必做需求。锁定渲染器直接呈现上游计算与质量评价，输入变化或手改 Markdown 均须重新渲染 | 核实用户要求是否全部识别，检查出处、局限、结论和措辞 |

**交接顺序**　第二节点预检、导入并读回 openLCA 模型。第三节点复核已导入系统后计算，按本轮计划逐项留存原始返回。第四节点只读上游，不调用 openLCA。静态检查可核对已提交的文件是否相符，实际数据库连接、工具证据真实性和研究判断仍需审核者核实。

**情景与版本**　清单的 `case` 和 `scenario` 联合标识情景。当前结果格式每轮共用一个功能单位与一种 LCIA 方法，每个情景对应一个产品系统。相对百分比的基准为零时写 `null`。回溯使用 `.revN` 保留旧版，后续节点按宿主绑定的最新上游路径读取，不自行拼接版本号。第三、四节点共享 `report/`，分别拥有互不重叠的文件。

**预算与回溯**　每个节点最多 10 次派工、3 次返工、3 次校验重试。后续节点可以申请回溯任一上游节点，全流程最多 2 次。研究设计存在关键歧义时说明缺口，不能将用户输入作为可重写的工作流节点。

## 配置与验证

工作流定义位于 `<id>/workflow.yaml`，节点和角色分别位于 `nodes/<node>/node.yaml`、`nodes/<node>/agents/<agent>.yaml`。运行记录保存在 `workspace/runs/<workflow>/<node>[@revN]/<agent>/`。模型键为 `{workflow}/{node}.{agent}`。

改动后运行 `npm run doctor`、`uv run python src/scripts/dev/lint_workflow_packages.py`、三项 `lint_spec_*.py` 检查及 `uv run pytest -q src/tests harness/specs`。测试用临时工作区与模拟 agent，不需要操作生产数据库。
