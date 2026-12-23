# 报告生成与交付

核对用户的研究设计、清单、背景映射、模型台账、计算计划、results.json、raw 和 analysis.json 中已审核的解释、质量评价、结论与限制。全部上游文件只读，严格使用本轮 inputs 指向的版本。不得重新导入、调用计算或改写结果。若需补算或改模，指出证据并请求回溯到计算与解释或更早节点。

**整理交付。** 忠实呈现上游分析及其证据，不新增没有依据的归因或重做分析。 用 `spec_scaffold(slot="report_json")` 创建骨架，编辑 lca_report.json。可在 evidence 中补充可核对的 title、doi、url、dataset 和 data_nature，在热点行标明 data_nature。provenance 的 based_on_plan_calc_id 可引用唯一的 product_system；可直接引用已审核的计算项 id。

**锁定渲染。** 用 `spec_render(slot="report_md")` 生成报告。不要手改 Markdown；运行 spec_validate，通过后提交。

functional_unit_alignment 每个产品系统一行，分别写 case、scenario、product_system、reference_flow（名称）、reference_flow_id（台账 UUID）、unit、amount、functional_unit、item_ids、basis。case 和 scenario 分开写，逐字使用上游值。item_ids 回指适用清单条目。goal_scope.functional_unit 与 results.functional_unit 相同，impact_method 写结果中的方法名或“方法名 (UUID)”。每个情景至少一条 results_commentary，每条引用本情景的 raw 或本轮 results 证据。证据的 raw 和 results 路径须指向本轮实际版本，如 report/raw.rev1/a.json。内部回溯不要求填写外部修订意见表。

报告须包含：

- 研究要求落实表：要求及计划/修订位置、必做/可选、情景或分析、完成情况和证据位置。`requirements_traceability[].status` 取 `met | partial | not_met | na`，证据可指向 raw；主张的出处分类写入 `provenance[]`。
- 功能单位—参考流—amount 对照及模型范围，前景清单与映射回指 item_id。
- 主情景比较、必做敏感性结果、完整性/一致性与不确定性讨论；限制、代理、排除和未解决项。
- 出处表：主张、provenance（仅 `tool_backed` 或 `llm_inferred`）、依据路径、局限。

渲染器直接读取上游 analysis.json 并呈现逐情景解释、四项质量评价、结论与限制。仅补充有依据的报告说明，不增加计算或改写判断。当前工具只提供 LCIA 类别汇总，不提供过程贡献分解；贡献/热点类主张无分解 raw 时写者按规则填 `llm_inferred` 出处表行，不得伪装成工具测得的贡献百分比或过程贡献分解表。LCIA 类别总量本身仍必须来自工具 raw，不能用叙述顶替计算失败。

## 验收与返工

报告须准确可读、中文解释完整，数值能回链本 run 的正式 raw，全部必做要求有证据落实（解释类可经出处表）。导入失败、断链、空结果、resource_released 不为 true、错误计算基准、硬计算类缺口，或出处表缺失/provenance 越界，均不得通过。完成表格不等于完成研究解释。

只交付 report/lca_report.json 与 report/lca_report.md。报告的功能单位及参考流数量必须与对应情景的实际计算一致。未经计算的贡献、热点不得给出精确比例。
