# spec（只读说明，固定不可定制）

harness-edit 不新建、不修改 spec；用户要新 spec 或改 spec 时需要单独授权。

## 产物 spec（`harness/specs/<id>/spec.yaml`，`kind: product`，`format: spec-package/v2`）

字段：`id`、`version`、`title`、`prompt`（`prompt.md`）、`outputs`（槽位 → `role: authority | derived | dir`，可带 `schema` / `skeleton` / `derived_from` / `render`）、`inputs`（`{spec, slot, optional}`，引用上游产物）、`checks`（`checks/x.py:fn`，`severity: block | warn`）、`render`（派生槽位渲染脚本，`sha256` 锁定）。

- 校验只看文件：check 只能读 `ProductCheckContext` 的 `outputs` / `inputs` / `rev` / `workspace` / `repo_root` / `knowledge`（及 `read_json` 等读取助手），不得访问角色、轮次、出口、审核状态，也不得读环境变量（I8，`lint_spec_checks.py` 强制）。
- 独立 CLI：`uv run --no-sync python -m harness.tools.shared.spec_runtime.cli check <spec> --slot name=path … [--input name=path] [--workspace <ws>] [--repo-root <repo>]`。
- 工作流节点只能从现有产物 spec 中选（`produces.spec`），槽位名必须是该 spec 的 `outputs` 名。

## 通讯 spec（全仓唯一 `harness/specs/message/`，`kind: message`）

`schema`（消息结构）、`intents`（`dispatch` / `report` / `review` / `blocked` 及各自发送方与必填字段）、`prompts/{orchestrator,subagent,reviewer}.md`（宿主默认角色提示词）、`checks`。不新建第二个。

## 不变量（harness-arch-v6 §8）

| 不变式 | 状态 | 内容 |
|---|---|---|
| I1 完成守卫 | **改写** | 节点只能经编排者 `deliver exit=submit` 结束为 `passed`；宿主在提交时对全部 `produces` 槽位（rev 已解析）跑产物 spec schema + block 级 checks，全过才收。审核摘要只作 warn 审计（§6.2），不再是门禁。 |
| I2 结果隔离 | **改写** | 子 agent 不能直达任何终态，只能 `send` 给编排者；消息 `files` 不改变写权，只授予接收方读权；节点交付只认 `produces` 槽位。（`results` 形态删除。） |
| I3 回执 | **删除** | receipt 形态不存在；通讯 spec 没有 `delivers` 概念。 |
| I4 可交卷 | **改写** | 加载期：`node.yaml: orchestrator` 恰好引用 1 个 `kind: orchestrator` 的 agent 文件、`node.yaml: agents` 至少引用 1 个子 agent 文件；`produces.spec` 存在且为 product；所有必需槽位被 worker `writes` 覆盖。编排者出口集合由宿主固定，恒可交。 |
| I5 可退出 | **改写** | 编排者恒有 `blocked` / `failed`，子 agent 恒可发 `intent: blocked`；这些出口的校验只看载荷，不读文件。 |
| I6 写者 | **改写** | 权限（`writes`/`allow`/`access`/`tools`）只在 agent 文件声明，`node.yaml` 不声明权限（D18）；`writes` 只能出现在 `kind: worker` 的 agent 文件上，且只能填本节点 `produces.slots` 的槽位名；编排者零写权（系统工具固定 `harness_control` 的 `send`/`deliver`/`node_status` + 文件只读）；reviewer 只读，不给笔记目录写权；只有声明了 `writes` 的 worker 可写自己的笔记目录 `runs/<workflow>/<node>/<agent>/`（D22，O5）。写授权按文件，不按父目录（D22，O7）。宿主按 agent 编译进各自 pi 会话的 launch spec / PathGuard（§4.5）。 |
| I7 回溯 | **改写** | `redo_upstream` 由编排者发起，宿主校验目标与 `max_redos` 后保存完整载荷再入队；不需要 reviewer 批准（D10）。 |
| 新 I8 | **新增** | 产物 spec 中立：checks 只读 `ProductCheckContext`，不得访问角色、轮次、出口、审核状态（lint 强制）。 |
| 新 I9 | **新增** | 工作流包封闭：只引用已有工具 id、已有产物 spec id 与 `harness/rules/` 规则；包内只允许 `workflow.yaml` 和 `nodes/<node>/{node.yaml, agents/<id>.yaml}`，不得出现 `nodes/<node>.yaml` 单文件、提示词 `.md`、schema / checks / spec.yaml / `.claude-plugin`。**分层引用（D17、D18）**：`workflow.yaml` 只按名字引用节点；`node.yaml` 用必填 `orchestrator: <id>` 与必填 `agents: [<id>...]` 引用 agent 文件，不内联 agent 配置；`agents/` 放全部 agent（含 `kind: orchestrator`），agent id = 文件名；引用缺失、文件未被引用、悬空 id、kind 与引用槽位不符均报错（§4.2.1）。**保留 agent id（D22，O7）**：agent id 不得为 `messages`、`results`、`_run`、`status`、`attempt_*`、`host` 与终态名（`done`、`failed`、`blocked`、`redo_upstream`），违者加载期报错。 |
