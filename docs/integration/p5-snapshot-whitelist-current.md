# P5 快照精确白名单（CURRENT）

基线：`src/tests/snapshots/head-50662373/`（不修改）。新鲜快照须经 `src/tests/t_repo/test_snapshot_stable.py` 收紧后的逻辑比较。本篇是现行准确版本；`.local` 中更早的候选白名单仅作历史，不以之为准。

## spec_binding

### 三角色写者（6 个，精确契约）

`bom-extract-{02,03,04}__*__executor__attempt1.json`、`fixture-trio__fixture-trio__executor__attempt1.json`、`lci-mapping-04` / `lci-triage-04` executor binding：

- 不得含退役 `spec.package_hash` / `spec.rules_hash`
- `outcomes == {done:{required:[summary,artifacts]}, blocked:{required:[reason]}}`
- `status.enum == ["blocked","done"]`，`required == ["status"]`
- `binding_hash` 必须与 `{route_field, outcomes, input_schema, spec_id}` 重算一致（与 `compile_binding` 相同）
- 其余顶层字段（`protocol/agent/node_id/spec/route_field/tool.name`）与剥退役键后的基线相等

### 其它 binding

剥历史基线退役键后与新鲜 JSON **严格全等**（含 `binding_hash`、enum、outcomes）。

## 提示词（system）

### 三角色写者 system（6 个）

对基线施加登记变换后与新鲜输出全等：

1. 插入 `# 交卷（写作者）` 块（规则 30，见 `test_snapshot_stable._SUBMIT_WRITER_BLOCK`）
2. 工具行：`本角色无交卷…` → `完成时调用 mcp__submit__submit`
3. 角色行：
   - **benchmark（F1 后）**：`写完后调用 mcp__submit__submit`，以 done（summary + artifacts）…；受阻 blocked（reason ≥20 字）
   - **fixture-trio**：`写完后调用 mcp__submit__submit` 以 done 交回编排者

### 白名单句（恰好 1 次）

`可用取值以工具描述中的出边枚举为准。`

适用于：真·两角色 system；三角色 reviewer/orchestrator system；solo executor 仅多该句者（如 `bom-decomposition-01`）。比较时剥句后与基线全等。

### user / 其它

- 全部 `*__user.txt`：**逐字节**与基线一致
- `submit_schema_*.json`：逐字节一致
- 禁止新鲜 `*__system.txt` 出现「无交卷」「不调用 mcp__submit__submit」「不要调用 `mcp__submit__submit`」（由 `test_fresh_system_prompts_no_no_submit_contradiction` 守卫）

`.benchmark` 六个写者模板在 P5 已加 `spec: {from: produces}` 并替换无交卷句（字面 `mcp__submit__submit`，F2=A）。

### P7c 离线默认通道与回退快照

离线默认通道为 `harness_work`，设置 `HARNESS_WORK_SERVER=legacy_submit` 可运行原通道。回退模式沿用上面的 P5 白名单。比较新鲜 user 提示词与冻结基线时，只将当前仓库的 `.local/spec-v21-impl/snapshot-ws/` 完整绝对路径前缀替换为冻结时的同一工作区前缀。同树两种模式之间直接比较原始字节。

默认模式的 50 份 system 提示词仅允许将 `mcp__submit__submit` 改为 `mcp__harness_work__submit`。50 份 user 中，只有 `bom-extract-01__bom-extract-01__executor__attempt1__user.txt` 的交付说明允许同一替换，其余 49 份无工具名且逐字节相等。默认提示词禁止残留旧名、未展开的占位符及否定交卷句。两种模式的文件集合、schema 和绑定一致，绑定沿用原路由指纹并排除已退役的内容哈希。默认模式重复生成的顶层文件和绑定逐字节一致。

### P8 角色包迁入与 30-submit 泛化精确白名单

对照冻结 system 快照，回退通道只允许以下五种变换。规则、角色段和工具段的其余字节继续逐份比较。

| 快照集合 | 份数 | 允许的变换 |
| --- | ---: | --- |
| 全部 reviewer | 20 | 原审核交卷块替换为完整通用交卷块，紧接 review-verdict 规格正文和使用规则。 |
| 两角色及 solo 的非薄档写者 | 15 | 原完整写作者交卷块替换为完整通用交卷块。 |
| 三角色写者 | 6 | 保留已登记的 P5 角色行和工具行变换，在已登记的位置插入完整通用交卷块。 |
| 全部 orchestrator | 6 | 原主 agent 交卷块替换为完整通用交卷块，紧接 orchestrate 规格正文和使用规则。 |
| 三个 benchmark 01 薄档写者 | 3 | 原薄档交卷块替换为通用块中的 structured_params_native 与 omit_unused_no_null 两项。 |

P7c 的双模式工具名可逆比较、50 份 user 的窄路径规则及单文件工具名白名单继续生效。绑定、路由指纹和两个 submit schema 沿用此前基线。注入审计记录实际绑定的规格 ID 和生效的使用规则 ID。

### P9 BOM 与 Mapping 的包迁移

本项仅适用于 `full-lca` 的 `lca-bom`、`lca-mapping` 和 `revise-lca` 的两个对应修订节点，共八组角色快照。其余 42 组沿用 P8 的逐字节门禁。

| 快照 | 唯一许可的 P9 变换 |
| --- | --- |
| 四份 executor system | 在通用交卷规则之后插入对应包的 workspace spec 块。按原文字节移入旧单文件交付说明、交卷状态选择和包声明的共享规则（BOM 为资料来源、清单完整性；Mapping 为清单完整性、背景适配、openLCA 红线）。删除原位置的同一规则块，其他段落保序。 |
| 四份 reviewer system | 与 P8 完全相同。 |
| 八份 user | 结构摘要的旧单文件引用去除 `.yaml`。仅 executor 将原交付说明替换为「交付说明见系统提示词中的 `<spec id=…>`。」。 |
| 四份 executor binding | 绑定同 ID 的 1.0.0 workspace 包目录，按包编译三个原出口及工具输入 schema，重新核算路由指纹。其余字段、另外 46 份 binding、两份交卷 schema 及 manifest 与 P8 一致。 |

两种工具名的可逆比较继续覆盖全部 50 组，仍仅允许原登记的工作区前缀归一。

## P10b 全量与修订报告节点

相对 P10a，153 份快照中有 8 份变化，仅涉及 `full-lca/lca-report` 和 `revise-lca/lca-report-revise`。

- 两份 executor system 将状态选择、计算基准与解释、openLCA 红线移入交卷段后的报告 spec 块，按包声明插入报告正文和生成与交付规则。
- 四份 user 将主交付路径切到 `report/lca_report.json` 并附报告 schema 摘要。executor 指向 system 规格，reviewer 展示包正文。修订节点的输入同时列出上版报告 JSON、结果 JSON、Markdown 和 raw 目录。
- 两份 executor binding 改用 `harness/specs/lca-report` 的 workspace 契约，精确校验三个出口、输入 schema 与重算的路由指纹。
- 其余 145 份逐字节保持 P10a，其中包括两份 reviewer system 和两份 reviewer binding。双模式仍沿用 P7c 的工具名可逆替换门禁。

## P11 单通道快照

相对 P10b 默认通道，50 份绑定和 50 份 user 保持原字节。50 份 system 中仅报告修订节点 executor、reviewer 各替换一次格式参考，将旧模板路径更新为报告包路径。其余 48 份保持原字节。

退役两份旧交卷服务的 schema 快照，manifest 仅列 100 份提示词。新鲜文件总数为 151。冻结基线仍用于逐份比较，历史工具名按审计模块的常量精确映射到当前交卷工具名。
