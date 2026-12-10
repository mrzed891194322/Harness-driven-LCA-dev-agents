# harness 设计（v5 草稿 v2；第五、九节已按 v6 更新）：目录 · 注入 · GUI（2026-10-20 讨论整理）

> 状态说明：【已定】是 Du Yuan 明确同意的；【建议】是 Grok Bot 提出、尚待确认的。
> v2 相对 v1 的主要变化：会话注入顺序、统一反馈文件、角色目录化（prompt.md + access.yaml）、权限用默认值 + GUI 开关、agent 卡片布局。

## 总原则
- 【已定】harness/ 只有五个目录：rules、specs、knowledge、tools、workflows。
- 【已定】先做最简版：去掉现有全部 rules、tools、specs，只加必要的，先把工作跑通。
- 【已定】可以放开设计，充分利用 pi 原生功能（原生 MCP、会话事件等）。
- 【已定】最小元素、自由组合：规则、角色、权限、工具、交付内容各自独立，在节点/agent 上拼接。
- 【已定】格式约定：给模型读的提示词一律 md；给宿主用的结构化配置（权限、schema、checks、节点）一律 yaml/json。
- 【已定】前后端有必要的状态变化都写进合适的日志，核心是便于开发调试、出错时能定位。
- 【已定】宿主关掉 pi 的自动加载：不注入 AGENTS.md（noContextFiles），不读 ~/.pi 和项目 .pi（【建议】用项目专用 agentDir、projectTrusted:false）。

## 〇、一个 pi 会话的注入顺序（生命周期）
【已定】按以下顺序注入：

| 顺序 | 内容 | 来源 | 注入方式 |
|---|---|---|---|
| 1 | 顶层规则 | `rules/global/` | 系统提示词 |
| 2 | 权限 | 全局默认 + 角色 `access.yaml` + 节点覆盖 + 宿主锁定 | 宿主 tool_call 拦截（不靠提示词） |
| 3 | 角色提示词 | `rules/roles/<角色>/prompt.md` | 系统提示词追加 |
| 4 | 工具和技能 | agent 的 `tools` | 宿主只注册列出的 MCP/技能 |
| 5 | 任务上下文 | `artifacts/plan/` + requires 上游产物 | `<plan>` 分段（全文）+ `<inputs>` 分段（路径+简述） |
| 6 | 交付内容 | `specs/<交付>/` | 命名分段（如 `<deliverable_bom>`，见第二节） |
| 7 | 返工意见（如有） | `runs/<节点>/feedback/round_N.md` | `<rework>` 分段，第 1 轮不注入 |

- 【已定】任务上下文与方法学约定合并：计划里已规定数据库版本、影响评价方法、阶段规则等，不另设方法学规则。
- 【已定】上游产物不注入全文，只在 `<inputs>` 列出本节点 requires 的文件路径和简要说明，并给读权限，由 agent 自己去读。
- 【已定】做法步骤 = 角色提示词（短要点）+ 技能（长步骤），目前覆盖够用。

## 一、rules（提示词）
| 层面 | 内容 |
|---|---|
| harness 目录 | 【已定】`rules/` 下平行子目录：`global/`（红线、语言、日志、知识库读取说明）、`roles/`。每个角色一个子目录 `roles/<角色>/`，内含 `prompt.md`（角色提示词）和 `access.yaml`（该角色默认读写权限，可没有，没有就用全局默认）。结构与 `specs/<交付>/` 一致。以后需要再并列新子目录。 |
| 注入 | 【已定】rules 进系统提示词（或其他提示词）。【建议】global 进系统提示词主体，role 的 prompt.md 按 agent 选一份追加。access.yaml 不进提示词，交给宿主执行（见第六节）。 |
| GUI | 【已定】agent 卡片上“角色说明”（prompt.md）和“权限”（access.yaml）分成两块显示（见第八节）。【建议】角色下拉选择，可查看/编辑文件内容。 |

## 二、specs（交付内容）
| 层面 | 内容 |
|---|---|
| harness 目录 | 【已定】每个交付内容一个目录（bom、lci 或用户自定义名），内含：交付说明提示词（`spec.md`，可空）、交付物结构 `schema.json`、检查声明 `checks.yaml`。【已定】每个交付内容先只有一套固定要求。【建议】检查的实现代码放 tools/，checks.yaml 只写 id + 参数。 |
| 注入 | 【已定】spec 首先是结构化文档，交付物要按它做结构化校验，才能判定交付或返工。【建议】spec.md + 宿主从 schema 生成的结构摘要进命名分段（如 `<deliverable_bom>`）；完整 schema 可按需读；checks 由宿主在节点结束时执行，不过就生成反馈文件、下一轮进 `<rework>`（见第五节）；审核者额外拿到检查结果，检查全过才交给审核者。以后可加“从 schema 生成的提交工具”。 |
| GUI | 【已定】用户在 GUI 设置交付内容时，填一段提示词（可空）和配套的交付物结构。【已定】spec 挂在节点层（produces），执行者和审核者共用，不在 agent 卡片里编辑。【建议】同时勾选检查、填参数；新建交付内容就是新建一个目录。 |

## 三、knowledge（知识库）
| 层面 | 内容 |
|---|---|
| harness 目录 | 【已定】`harness/knowledge/` 没有子目录，只放知识文件；计划（main_plan、revise_plan）挪到 `workspace/artifacts/plan/`。 |
| 注入 | 【已定】knowledge 是有读权限的目录，不作为提示词也不做成技能；专门写一条 rule 说明知识库内容和何时去读。 |
| GUI | 【已定】上传列表每个文件加类型按钮（知识/BOM/LCI），BOM/LCI 文件进 artifacts 对应目录（后做）。【已定】知识库默认可读，可在 GUI 中按 agent 关掉（见第六节）。 |

## 四、tools（技能 + MCP）
| 层面 | 内容 |
|---|---|
| harness 目录 | 【已定】`tools/` 下放 tool plugin（`<id>/` 含可选 `.claude-plugin` / `.mcp.json` / `harness.yaml` / `skills/`；布局借鉴 Claude Code plugin 规范）、`shared/` 共享库、`skills/` 产品技能、以及适配层 `_adapter/`。能力型知识做成技能，角色身份写在 rules/roles。 |
| 注入 | 【已定】每个 agent 的配置里列出 `tools: {plugins: [...], skills: [...]}`，宿主只把这些交给它；`plugins` 为 `harness/tools/<id>/` 下的 tool plugin id，由适配层展开为 mcp_bindings/skills。旧 `tools.mcp` 已移除。【建议】MCP 用 pi 原生 createMcpExtension，由宿主给配置、暴露方式设 direct；有技能的 agent 必须保留读文件工具。【建议】按 agent 设 MCP 工具白名单（如审核者只给 openLCA 查询类工具）。 |
| 最简起步 | 【已定】先最简：读写文件的基础工具 + openLCA MCP。【建议】openLCA MCP 先由代码编写专家导出工具清单逐个定去留：读、查、在本项目分类内建或改的保留；碰背景库、根目录或删除的去掉或由宿主拦截。旧的 artifact 相关 MCP 看清单再定。之后按顺序加：结构化校验 MCP、格式化操作 MCP、代码执行 MCP（受限 Python，只写本节点目录）。 |
| GUI | 【已定】agent 卡片“工具”块多选 MCP 和技能。 |

## 五、workflows（工作流、节点、agent）—— v6（harness-arch-v6，2026-12-10）
| 层面 | 内容 |
|---|---|
| harness 目录 | 【已定】一个工作流 = 一个包 `harness/workflows/<id>/`：`workflow.yaml`（只列节点 id 与工作流级字段 `plan_file`/`start_rev`/`max_redos`）→ `nodes/<node>/node.yaml`（requires、produces、inject、redo、budget、`orchestrator:` 与 `agents:` 引用）→ `nodes/<node>/agents/<id>.yaml`（每个 agent 一个文件：kind、prompt、model、tools、allow、writes、access 等）。上层只写引用，权限只写在 agent 文件；各级键集合严格（`backend/workflow/config.py`），包内不允许其他文件（I9，`lint_workflow_packages.py`）。不再有 orchestrations/ nodes/ agents/ flows/ 共享目录、引用或内联覆盖。 |
| 注入 / 运行 | 【已定】每个节点是星形：1 个编排者（kind orchestrator，统一提示词 `harness/specs/message/prompts/orchestrator.md`，不写自己的 prompt）+ ≥1 个子 agent（worker / reviewer）。子 agent 只能向编排者 `send`；编排者用 `send` 派工、收集结果，最后用 `deliver` 以 submit / blocked / failed / redo_upstream 结束节点。预算 `budget: {max_dispatches, max_rework, max_check_retries, on_exhausted}`。产物 checks 在 `deliver(submit)` 时由宿主执行，不过就把 `<check_failure>` 送回编排者。工作流严格线性；跨节点回溯由 `redo.may_redo` + 工作流级 `max_redos` 约束。 |
| 目录与权限 | 【已定】运行目录 `workspace/runs/<workflow>/<node>[@revN]/<agent>/`，每个 agent 只能读自己的目录（其余同节点 agent 目录默认拒读）；他人文件只能经消息 `files` 授权读取；只有写者（有 `writes`）可写自己的目录与列出的产物槽位文件（按文件授权），非写者不写任何文件；`runs/<node>/**` 整体授权已取消（D22 O5–O7）。保留 agent id：`messages`、`results`、`_run`、`status`、`attempt_*`、`host` 与终态名。 |
| 返工反馈 | 【已定】宿主检查不过 → `runs/<wf>/<node>/messages/check_failures/round_N.md`，作为 `<check_failure>` 交给编排者；审核者送回意见通过消息回到编排者，由编排者再派工。 |
| GUI | 【已定】预置工作流包在编辑器里选；节点卡片显示编排者与子 agent 列表。前端适配见 harness-arch-v6 §11 第 3 步（未实施）。 |

## 六、权限（access）
| 层面 | 内容 |
|---|---|
| YAML | 【已定】暂不建 `permissions/` 目录，用“默认值 + GUI 开关”。默认一律只读；写权限由 produces 自动给。agent 默认可读：计划、本节点 requires 的上游产物、自己的 `runs/<节点>/`；知识库和其他 artifacts 默认可读，可按 agent 关掉。角色 `access.yaml` 给角色默认值；GUI 中的覆盖写进节点 YAML 里该 agent 的 `access`。【建议】以后多个 agent 需要同一套特殊权限时，再抽成可复用元素。 |
| 执行 | 【已定】读和写限制都由宿主通过 pi 的 tool_call 事件拦截（同一处代码），拦截写日志；不靠提示词。需要严格隔离的 agent 不给 bash（bash 命令里的路径难拦全）。【建议】关掉的目录也不在提示词里提到。 |
| 宿主锁定 | 【已定】高于一切、任何配置都改不了：①计划永远可读；②只能写 produces 对应目录（+ 自己的 runs 目录）；③openLCA 只能在 `202606-harness-agent-LCA` 分类内改动。 |
| 工具权限 | 【建议】按 agent 设 MCP 工具白名单（如审核者只给 openLCA 查询类）。 |
| GUI | 【已定】agent 卡片“权限”块一排读写开关，默认值来自 access.yaml/全局；宿主锁定项显示为锁定、不可改。【建议】显示继承状态，改过的标“已修改”。 |

## 七、配置层级（GUI 模板的三层）
- 全局：模型和凭据、global rules、知识库读取说明、计划、日志级别、默认 access。
- 节点：requires、produces（即 spec）、节点级 rules/技能/MCP、流程表。
- agent（执行者/审核者）：模型与思考深度、role、access、tools（mcp/skills）、rules。
- 【建议】全局打底，节点追加，agent 细调；GUI 按同样层级显示和编辑。

## 八、GUI 上的 agent 卡片
【已定】从上到下：

| 顺序 | 块 | 内容 |
|---|---|---|
| 1 | 模型 | 模型 + 思考深度（thinkingLevel）。思考深度 GUI 目前没做，待办；pi 支持 thinkingLevel，注入时传入即可。 |
| 2 | 角色说明 | 角色提示词 `prompt.md` |
| 3 | 权限 | 读写开关（默认值来自 access.yaml，宿主锁定项显示锁定）；与角色说明分开两块，虽同在一个角色目录 |
| 4 | 工具 | MCP + 技能 |
| 5 | 规则 | 继承的全局规则 + 节点额外加的规则 |

- 【已定】spec 不在卡片上，挂在节点层；卡片只显示一行只读提示：执行者“交付什么”、审核者“审核什么”，点开可查看对应 spec。

## 待定问题
1. spec 注入细节（第二节【建议】部分）待确认。
2. openLCA MCP 工具清单待导出、逐个定去留。
3. MCP 工具白名单的粒度（按 MCP 还是按单个工具）。
4. 待办：GUI 模型设置加思考深度（thinkingLevel）下拉。


## Update (Commit A)
Rules, roles and specs are YAML files, not Markdown: see COMMIT_PLAN.md › Commit A.

## 九、目录重组（v6 取代 2026-10-22 的 I-50 三级共享目录）
- 【已定】`harness/workflows/` 每个子目录是一个自包含的工作流包（见第五节），不同工作流之间不共享节点或 agent 文件；复用靠 `harness-edit` 技能从模板或现有包复制。
- 【已定】agent 模型键为 `{workflow}/{node}.{agent}`（`backend/workflow/agent_models.py`），不做旧键迁移。
- 【已定】系统工具 server 为 `harness_control`（`send`/`deliver`/`node_status` + `spec_*`），由宿主按 agent kind 暴露；用户工具包放 `harness/tools/<id>/`，agent 文件用 `tools: [<id>]` + `allow:` 显式列出，不支持通配。`harness/tools/skills/` 已删除（D19）。
- 【已定】`results` 交付形态（结果区、`<result>` 块）已删除（D8）。
- 【已定】`rules/` 只放注入的规则正文（`global/`、`lca/`、`delivery/`），节点 `inject:` 写法不变。`rules/lca/openlca.yaml` 只留红线（I-51）。
- 【已定】GUI 文案「角色说明」改为「agent 说明」，样式按 599ed0a 不变。