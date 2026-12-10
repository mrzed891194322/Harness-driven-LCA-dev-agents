# 工具包问题清单（harness-arch-v6 §10.7.3）

| 轮 | # | 问题 | 必填 | 默认 | 可跳过条件 |
|---|---|---|---|---|---|
| 1 | T0 | 新建还是修改已有工具包？修改哪个 id？ | 是 | — | 指令已说明 |
| 1 | T1 | 工具包 id 与一句话用途（写入 `harness.yaml` 的 `title` / `summary` 与 `README.md`） | id 必填；用途建议填 | id 无默认 | 修改流程中 id 不变则跳过 |
| 1 | T2 | 提供 MCP server、技能（`skills/<name>/SKILL.md`），还是两者？ | 是 | 无默认 | 修改且不改组成则跳过 |
| 2 | T3 | MCP 启动方式：`command`、`args`、`env`；传输方式 | 有 MCP 时 command 必填 | 传输 `stdio`（只支持 stdio）；args 默认 `uv run python ${CLAUDE_PLUGIN_ROOT}/main.py`；env 默认无 | 纯技能包跳过；选 HTTP/SSE 时说明暂不支持 |
| 2 | T4 | 代码从哪来：已有脚本路径，还是需要新写 MCP server 代码？ | 有 MCP 时必填 | 无默认 | 纯技能包跳过 |
| 2 | T5 | 技能内容：技能名、用途、何时调用、正文要点 | 有技能时必填 | 技能名默认同工具包 id（转 kebab-case） | 纯 MCP 包跳过 |
| 3 | T6 | `harness.yaml` 权限：每个工具归 `readonly_tools` / `write_tools` / `deny_tools`；`tool_timeout_sec` | 有 MCP 时必填；每个工具恰好归一类 | 超时参照相近现有包（只读检查类如 `bom_claims_check` 为 30 秒；须确认） | 纯技能包跳过；工具清单可从仓根用 `lint_tool_packages.py --probe --only <id>` 列出后逐个问 |
| 3 | T7 | 哪些工作流的哪些节点 / 子 agent 可以用它？现在就挂进去吗？ | 否 | 默认只建工具包，不改任何工作流包 | 用户不关心时跳过 |
| 4 | T8 | 汇总确认：列出将写入 / 修改的文件与内容 | 是 | — | 不可跳过 |

T7 回答「现在挂进」时，对每个目标工作流包转入修改流程，只改对应**子 agent** 文件 `agents/<id>.yaml` 的 `tools` / `allow`，并单独确认；编排者文件不挂工具包。

用户工具包不得声明系统动作 `send` / `deliver` / `node_status`，也不得声明 `lifecycle_tools`（只属于宿主绑定的 `harness_control`）。

## 报错 → 问题编号

| 报错片段（lint_tool_packages） | 回到 |
|---|---|
| `plugin.json` / 名称 / 目录名 | T1 |
| `MCP server … 在 harness.yaml servers 里没有权限清单` / `servers.X 没有对应的 MCP server` | T2、T3 |
| `stdio-only` / `needs stdio command` / `still contains '$'` | T3 |
| `重复` / `同时在 … 和 …` / `未归入任何权限类` | T6 |
| `系统动作` / `lifecycle_tools` | T6（改归类或删去） |
| `frontmatter 缺少 name/description` | T5 |
| `probe …: no tools/list reply` | T3、T4（启动方式或代码问题；代码问题交代码编写专家） |
