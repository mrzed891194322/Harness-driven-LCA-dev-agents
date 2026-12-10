# tool-name

一句话用途。

- MCP server：`tool_name`（stdio，`uv run python ${CLAUDE_PLUGIN_ROOT}/main.py`）；权限见 `harness.yaml`。
- 技能：`skills/tool-name/SKILL.md`。
- 挂载：在工作流包子 agent 文件 `agents/<id>.yaml` 写 `tools: [tool_name]`（可加 `allow`）。编排者不挂工具包。
