# 工具包（harness/tools/<id>/）

包内布局借鉴 Claude Code plugin 规范，另加 harness 专用权限文件。模板：`templates/tool-package/`。

- `.claude-plugin/plugin.json`（`name` 必填，kebab-case）。纯技能包也要有它才会被发现。
- `.mcp.json`（`mcpServers`；路径用 `${CLAUDE_PLUGIN_ROOT}`；只支持 stdio）。纯技能包删掉。
- `skills/<name>/SKILL.md`（frontmatter 必须有 `name`、`description`）。
- `harness.yaml`：`title` / `summary`，以及每个 server 一节权限：`readonly_tools` / `write_tools` / `deny_tools` / `tool_timeout_sec`。server 暴露的每个工具恰好归一类。`lifecycle_tools` 只属于宿主绑定的 `harness_control`。
- `README.md`。

挂载：写在工作流包**子 agent** 文件 `agents/<id>.yaml`：

```yaml
tools: [bom_claims_check]
allow:
  bom_claims_check: [check_claims]   # 键是 .mcp.json 的 server 名
```

没有 `writes` 的子 agent 拿不到 `write_tools`；`deny_tools` 永不授予。编排者不挂工具包。

系统工具 server `harness_control`（`send` / `deliver` / `node_status`，以及写者用的 `spec_inspect` / `spec_validate` / `spec_scaffold` / `spec_render`）由宿主按 agent 绑定，不写进 `tools`；用户工具包不得声明这些系统动作。

`${CLAUDE_PLUGIN_ROOT}` / `${CLAUDE_PLUGIN_DATA}` / `${CLAUDE_PROJECT_DIR}` 在进 pi 前展开为绝对路径；工具 id 为 `mcp__<server>__<tool>`。`harness/tools/shared/` 放共享库，`_adapter/` 是适配层，二者不是工具包。暂不支持 hooks / commands / agents 与 HTTP/SSE MCP。

校验：`uv run --no-sync python src/scripts/dev/lint_tool_packages.py [--root <项目根或暂存包目录>] [--probe] [--only <id>]`。`--probe` 启动 server 调 `tools/list`，要求每个工具都已归类；探测要从仓根跑。

详见 `docs/architecture/MCP_TOOLS.md`。
