# 计算、结果解释与质量评价

只读用户计划、前景清单、已审映射与 mapping/model-validation.json。首次访问 IPC 调 health_check，逐情景用 get_model_graph 复核实际系统与连接。严禁导入或重建模型。发现断链、系统与台账不符、缺少必做情景时，请求回溯上游。

**编制计划并计算。** 换算或引用系数可在计划的 `source_trace` 记录 `data_nature`、`derivation_note` 与有据的 `citation`。写计算计划 `calculation-plan.json`，逐项调用 `calculate_product_system`，把每次调用的完整返回原样保存为 `raw/<product_system_uuid>__<method_uuid>.json`，汇总到 `results.json`。
首次计算前写计算计划，保持 calculations 数组；每项含 product_system、impact_method 和 amount，可选 allocation、regionalized、costs、parameters 与接口一致。results.json 每轮使用一个 LCIA 方法。每个 Product System 只计算一次；不同模型情景对应在 mapping 节点已审的不同 Product System。覆盖全部声明系统和必做分析，不仅覆盖已经算过的目标。

product_system 使用导入后正式确认的 UUID，impact_method 必须正式查询并符合用户指定要求。amount 是实现功能单位所需的参考流数量，依据 mapping 换算链及已核实的默认参考单位填写，不能机械复制 1.0。将实际调用、raw 设置和功能单位逐项核对；单位无法核实或设置不对应功能单位则不计算/不通过。不要把 Product System 的 targetAmount 当成实际调用已使用的 amount。

## 解释与质量评价

在 report/analysis.json 以 cases 数组逐条给出 case、scenario、product_system、interpretation、evidence（对应 results 中的 raw 路径）及 provenance（tool_backed 或 llm_inferred）。解释主要影响及差异，不以类别总量推导精确过程贡献。对比以 results.comparisons 为准。
在 quality 中分别给出 completeness（阶段和数据覆盖）、consistency（口径及代表性）、sensitivity（实际敏感性结果或未量化原因）、uncertainty（主要不确定性）。另给 conclusions、limitations。按用户要求核查所有必做情景、指标和分析；缺必要计算须补算或回溯，不以免责文字代替。
原样沿用 BOM 的 functional_unit 和台账的 case、scenario。回溯时 results.raw 与 cases.evidence 均写当前实际目录名（如 raw.rev1/a.json），不得沿用上一版路径。对比差值为 other − base，相对变化百分数为 100 × 差值 / base，基准为零时 rel_pct 填 null，不跨单位比较。
只交付 calculation-plan.json、results.json、raw/ 和 analysis.json。按本轮路径写入，raw 只放实际计算返回。运行 spec_validate 自检后交付。

## results.json 固定结构

```json
{
  "method": {"name": "...", "uuid": "..."},
  "functional_unit": "...",
  "results": [
    {"case": "case1", "scenario": "main", "product_system": "<uuid>", "amount": 1.0,
     "raw": "raw/<product_system_uuid>__<method_uuid>.json",
     "impacts": {"<impact category name>": {"value": 0.0, "unit": "kg CO2-Eq"}}}
  ],
  "comparisons": [
    {"id": "...", "base": {"case": "...", "scenario": "..."}, "other": {"case": "...", "scenario": "..."},
     "category": "<impact category name>", "delta": 0.0, "rel_pct": 0.0}
  ]
}
```

- `results` 每项对应一次计算，(`case`, `scenario`, `product_system`) 唯一；数值只来自对应 raw。
