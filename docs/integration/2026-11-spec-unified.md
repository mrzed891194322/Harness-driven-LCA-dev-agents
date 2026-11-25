# Harness 统一 Spec 包（v2.1）实施整合记录

## 基线

| 项 | 值 |
|---|---|
| 实施工作树 | `/home/yuandu/Programming/wt-spec-unified-20261124` |
| 分支 | `feat/spec-unified-v21` |
| 主仓对照 HEAD | `50662373eb43df5ea20da2a70dc1794a450978f1` |
| 本工作树当前提交（P5 已验收） | `29baba3f5e28faf8eafb98c2e5cc80d0ed45c841`（parent `5f9616f21396258f503ffbad38e4f2532c6eaa59`，P4-FIX） |
| 权威计划 | `opus-implementation-plan-v2.1-unified-spec-20261124.md` |
| 计划 SHA256 | `bfd7c17c1577a734abb0a3701e707a29c7071f30c3a000a8862d517077cda313` |

本文件保留 P0 起的整合台账；P5 已验收后的专项决定见同目录分篇，不把运行证据整包入库。

## §4.2 隔离树导出（待 P1a 登记双哈希）

来源树：`/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122`，只读。

| 题 | 状态 |
|---|---|
| (a) 深指纹 | 已导入（`16ff89c7`）；`tool_call_fingerprint.ts` 隔离 sha256 `e10601ac5e8e9240c2f1942f2fb41725bf7e8d591652a7f642c20577f54d224e` |
| (b) 库名 | 已剥离导入（`dc00849a`）；`category.py` 工作树 sha256 `7da51023e95ffdfea671c8f81aad99892a5487ebf27c81aa2c8be8d211a5b348`，隔离全文 `37f262274d40b8ef23bfc90f20e9cbba049609ba6b045d1ec326e3a126588082` |
| (c) approve 反馈 | 已导入（`19197552`） |
| (d) 导入子分类锁 | 独立评审，本轮不导入 |
| (e) 三角色 YAML | 不导入 |
| (f) config.toml | 不导入 |

## Track 状态

| Track | 状态 |
|---|---|
| P0 基线护栏 | 已实施（见下方 P0 验收记录） |
| P1 T4 系统化 | 已随后续阶段推进；隔离树 (d) 仍不导入 |
| P2–P4 | 已实施并提交；P4-FIX HEAD 为 `5f9616f21396258f503ffbad38e4f2532c6eaa59` |
| P5 显式 submit 与通用路由 | 已本地提交并经理负责人离线实施验收：`29baba3f5e28faf8eafb98c2e5cc80d0ed45c841`。不是全绿/部署验收。专项决定见下方分篇。 |
| P6 results 形态 / 扩展演练 / 中立性 | 本分支本提交落地离线阶段（非全绿或部署验收）。[N6 扩展中立性与 ①-D 目录浏览边界](p6-spec-neutrality.md) |
| P7 `harness_work` 吸收 submit | 未开始；`{{submit_tool}}` 与开关翻转见 [p5-submit-tool-token-deferred-p7c.md](p5-submit-tool-token-deferred-p7c.md) |
| P8–P11 | 未开始 |
| F1 / F2（pi npm 升级、技能更新含 T1–T4 更名） | 后置 |
| import-subtree-lock / trio-adoption | 未导入 |

## P5 已验收决定（分篇）

- 去 spec 内容哈希（用户偏离）：[p5-no-spec-content-hash.md](p5-no-spec-content-hash.md)
- 模板 token 延至 P7c：[p5-submit-tool-token-deferred-p7c.md](p5-submit-tool-token-deferred-p7c.md)
- 快照精确白名单（CURRENT）：[p5-snapshot-whitelist-current.md](p5-snapshot-whitelist-current.md)
- 必过三文件适配登记：[p5-must-pass-adaptation.md](p5-must-pass-adaptation.md)

## 快照白名单

- 历史基线目录：`src/tests/snapshots/head-50662373/`（P5 **未改**）
- 生成器：`src/scripts/dev/snapshot_prompts.py`
- 比较逻辑与现行精确白名单：见 [p5-snapshot-whitelist-current.md](p5-snapshot-whitelist-current.md)。旧稿「当前：无白名单条目」已过时，以该篇为准。

## 测试迁移登记

- P5 必过三文件仅合法 submit / 路径适配，不改断言语义：见 [p5-must-pass-adaptation.md](p5-must-pass-adaptation.md)。
- P5 已验收局限（不为全绿改断言）：`test_plan_isolation.py::test_gui_plan_saved_under_artifacts_plan`（L20，`plan_path` 返回 `main_plan.yaml`，测试期望 `.md`）；`test_service.py::test_start_status_and_plan`（L32，`FileNotFoundError` 于 `main_plan.md`；写盘落在 yaml）。二者相对 P5 提交无测试改动，属既有测试期望与产品默认扩展名不一致。

## P0 验收记录

- `uv run pytest src/tests/t_repo`：6 passed
- `uv run pytest src/tests`：456 passed / 28 failed（与 conftest 无关；`test_runner.test_terminate` 等在无 conftest 改动时同样失败，属环境/基线 LangGraph 保险丝）
- `src/pi-runtime`：`npm test` 62 passed
- 快照两次生成：`test_snapshot_generation_is_deterministic` 通过

证据目录（不入库）：`.local/spec-v21-impl/`
