# Harness 统一 Spec 包（v2.1）实施整合记录

## 基线

| 项 | 值 |
|---|---|
| 实施工作树 | `/home/yuandu/Programming/wt-spec-unified-20261124` |
| 分支 | `feat/spec-unified-v21` |
| HEAD | `50662373eb43df5ea20da2a70dc1794a450978f1` |
| 权威计划 | `opus-implementation-plan-v2.1-unified-spec-20261124.md` |
| 计划 SHA256 | `bfd7c17c1577a734abb0a3701e707a29c7071f30c3a000a8862d517077cda313` |
| agy（元信息） | 1.5.16（计划撰写时记录；不影响架构） |

## §4.2 隔离树导出（待 P1a 登记双哈希）

来源树：`/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122`，只读。

| 题 | 状态 |
|---|---|
| (a) 深指纹 | P1a 待导入 |
| (b) 库名 | P1a 待导入 |
| (c) approve 反馈 | P1a 待导入 |
| (d) 导入子分类锁 | 独立评审，本轮不导入 |
| (e) 三角色 YAML | 不导入 |
| (f) config.toml | 不导入 |

## Track 状态

| Track | 状态 |
|---|---|
| P0 基线护栏 | 已实施 |
| P1 T4 系统化 | 进行中 |
| P2–P11 | 未开始 |
| F1 / F2 | 后置 |
| import-subtree-lock | 未导入 |
| trio-adoption | 未导入 |

## 快照白名单

- 基线目录：`src/tests/snapshots/head-50662373/`
- 生成器：`src/scripts/dev/snapshot_prompts.py`
- 后续阶段若快照必须变化，在此登记文件与批准人（当前：无白名单条目）

## 测试迁移登记

- P5 起见 v2.1 计划 §5.7 清单；P0 仅新增 `src/tests/t_repo/*`，不改既有断言。

## P0 验收记录

- `uv run pytest src/tests/t_repo`：6 passed
- `uv run pytest src/tests`：456 passed / 28 failed（与 conftest 无关；`test_runner.test_terminate` 等在无 conftest 改动时同样失败，属环境/基线 LangGraph 保险丝）
- `src/pi-runtime`：`npm test` 62 passed
- 快照两次生成：`test_snapshot_generation_is_deterministic` 通过

证据目录：`.local/spec-v21-impl/`