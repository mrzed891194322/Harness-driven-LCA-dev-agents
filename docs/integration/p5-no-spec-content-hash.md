# P5 决定：取消 spec 包内容哈希（相对 v2.1 计划的用户偏离）

## 决定

- **用户**（t75u）：2026-11-25 07:39 Asia/Shanghai，「不要 spec 哈希」。
- **含义**：取消将 spec 包字节级指纹作为生成、存储与运行期契约，而不是批准既有 `package_hash` 在快照里漂移。
- **状态**：已随 P5 提交 `29baba3f5e28faf8eafb98c2e5cc80d0ed45c841` 落地，并经理负责人离线实施验收。后续阶段（含 P6）不得恢复该内容哈希。

## 相对计划的偏离

权威计划 SHA256 `bfd7c17c1577a734abb0a3701e707a29c7071f30c3a000a8862d517077cda313` 要求 `package_hash` / `rules_hash` 写入 binding / `injection.json`，评估前复算，不一致报 `package_drift` 拒收。本偏离取消这些字段的生成、存储与运行时门闩。

## 现约定（已验收）

| 项 | 行为 |
|---|---|
| `Spec` 模型 | 无 `package_hash`、`rules_hash` 字段 |
| binding / `injection.json` | 不写入、不校验包内容哈希 |
| 运行期 | 无 `package_drift` 门闩 |
| 历史基线 `src/tests/snapshots/head-50662373/` | **不改**；比较时仅允许从历史基线侧剥退役键 `spec.package_hash` / `spec.rules_hash` |

中间实施一度用过内部 `_canonical_package_hash` 做同 id 冲突扫描；验收稿已改为直接内容比较，且不暴露为 API 或交卷门禁。

## 明确保留（未偏离）

- `binding_hash`：仅作路由契约指纹，与 `compile_binding` 相同，输入为 `{route_field, outcomes, input_schema, spec_id}`
- `outputs_digest` / `target_digest`，以及 `review_digest_missing` / `review_digest_mismatch` 的 fail-closed
- 产物与脚本类摘要（如 `submit_sha256`、渲染脚本指纹等），不是 spec 包内容哈希

过程证据留在工作树 `.local/spec-v21-impl/P5/NO-SPEC-HASH/`，不入库。
