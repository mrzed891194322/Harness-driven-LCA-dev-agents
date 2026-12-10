# 找到配置的写入位置

仓根 `config.toml` 管理 [gui] 面板端口、[openlca] 连接与目标数据库、[harness] 和 [pi] 运行配置。按本次授权修改具体配置，不在技能中粘贴凭据。

系统输出语言由 `harness/rules/global/10-language.yaml` 的 `{{language}}` 注入。每个 agent 的模型（键 `{workflow}/{node}.{agent}`）通过 `/api/workflow/agent-models` 读写，保存在 `.local/workflow-agent-models.json`；到下一次建会话时核对模型与思考档位。
