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
