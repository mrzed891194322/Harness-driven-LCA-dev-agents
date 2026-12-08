# 按 Claude Code 规范新增 harness plugin

1. 在 `harness/tools/plugins/<kebab-id>/` 建目录。
2. 写 `.claude-plugin/plugin.json`（`name` 与目录 id 一致、kebab-case）。
3. 写 `.mcp.json`，stdio server 的 `command`/`args`/`env` 里用 `${CLAUDE_PLUGIN_ROOT}` 指包内文件。
4. 实现 `server.py`（或包内脚本）；复用 `harness/tools/shared/` 业务逻辑。
5. 写 `harness.yaml` 声明各 server 的 readonly_tools / write_tools / deny_tools / tool_timeout_sec。
6. 可选 `skills/<name>/SKILL.md`。
7. 节点 YAML：`tools.plugins: [<kebab-id>]`；需要白名单时 `mcp_allow.<server>: [...]`。
8. 跑 `uv run pytest src/tests/t_harness/tools/test_claude_plugin_adapter.py -q`。

不要把 hooks/commands/agents 当作已支持能力；不要声明 HTTP MCP。
交卷仍走宿主绑定的 `lca_harness`，不要放进 plugin。
