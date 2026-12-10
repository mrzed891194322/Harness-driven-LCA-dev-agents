# P10 决定：旧产物兼容验收

## 决定

用户在 t335u（2026-11-25 22:41 Asia/Shanghai）决定「不需要兼容旧产物」。自 P10a 离线实施起，P9、P10 按新格式包契约和新合成、golden 夹具验收。迁包前产物回放和仅有 Markdown 的历史报告输入不再要求运行期兜底。本决定收入 `p10a-only.patch`，已封存的 P9 补丁保持原字节。

## 相对计划的偏离

权威终稿 SHA-256 为 `bfd7c17c1577a734abb0a3701e707a29c7071f30c3a000a8862d517077cda313`。本决定取消两项要求。

1. §5.11 L1318 的 `a33ee31b` 历史 mapping 产物回放及 warn 命中验收。
2. §5.12 P10b L1337 为旧纯 MD 历史输入通过 `requires_errors()` 而保留原 `report/lca_report.md` 依赖的约束，以及缺少结构化报告或结果 JSON 时的兼容验收。

## 现约定（新格式契约）

历史回放验收已关闭，后续阶段无需寻找该归档、重建样本或借用其他运行。报告包使用五个交付路径：`report/lca_report.json`、`report/lca_report.md`、`report/calculation-plan.json`、`report/results.json`、`report/raw/`。同源渲染、包级检查及提交复检使用新格式夹具。

P10b 成对切换报告与修订节点时，修订节点可直接要求上一版结构化报告、结果 JSON 及 Markdown。P10a 只落地包和运行期支持。

## 明确保留（未偏离 / 不得顺势豁免）

- 结果契约固定使用 `method`、`functional_unit`、`results`、`comparisons`，单情景的 `comparisons: []` 和基准为零的 `rel_pct: null` 均合法。
- 修订轮校验 `.rev<N>`、`raw.rev<N>/` 和修订摘要、意见矩阵及前后差异。原版与旧版产物继续受拒写保护。
- PathGuard 继续拒绝父级穿越、软链逃逸及对 plan、runs、规格等受保护路径的写入。
- 派生文件须通过 `render_mismatch`、`render_stale` 校验。清单的 `render.lca-report-md.sha256` 与尾注及审计中的 `renderer_sha256` 仅锁定渲染脚本本身。
- 五槽位的 `outputs_digest`、审核目标 `target_digest` 及路由契约指纹 `binding_hash` 继续生效。t75u 的 spec 内容哈希禁令仍适用，`package_hash`、`rules_hash` 保持退役。
- 内容覆盖类 checks 保持 warn。P11 获授权前，保留旧 submit 工具、旧单文件规格、共享 LCA 模板、兼容适配模块及冻结的 `head-50662373/`、`fixtures/runs/`。

> 2026-12-10 harness-arch-v6 更新：旧 submit 工具、`head-50662373/` 快照与 `src/tests/fixtures/{runs,submits,spec_roots,workflows}` 已删除；提示词快照改为 `src/tests/snapshots/harness-v6/`，交付改为编排者 `mcp__harness_control__deliver`。本文其余内容为历史记录。
