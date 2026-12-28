# 基于 Harness 的 LCA

用户通常从 Web 控制面板发起工作。研究任务的数据在本机项目目录，仓库维护的是可复用定义与运行实现。先读与本次请求直接相关的入口。

| 任务 | 本仓库的说明 |
|---|---|
| 启停面板、设置、服务诊断 | [.agents/skills/proj-ops/SKILL.md](.agents/skills/proj-ops/SKILL.md) |
| 修改界面、HTTP、共享稿、运行器、Pi 或控制工具 | [.agents/skills/code-dev/SKILL.md](.agents/skills/code-dev/SKILL.md) |
| 把一句话、提示、论文中的做法等变成工作流、节点、Schema 或 MCP | [.agents/skills/harness-edit/SKILL.md](.agents/skills/harness-edit/SKILL.md) |

## 当前边界

- 每次选一个目标。只有用户明确选用外部数据转换时，Python 才在目标前加一个转换节点。不限输入份数、文件类型、工作表数或记录数。
- LangGraph 落实节点配置的联系人范围，由 Agent 决定下一步。多人可以共写主文件，每个节点只有一位授权交卷人。
- `deliver()` 检查并保存当前稿。拒收保留会话和数据，禁止自动派工、清空工作稿或据此推断研究结论错误。
- 用户资料、个人扩展、凭据、正式成果均在 `.local/`。不要把这些内容加入 Git，也不要使用真实项目目录作为测试夹具。
- [文档索引](docs/README.md)包含操作、目录、协议与验证说明。仓库编辑说明由开发者使用，研究会话只接收获准的角色提示、资料和操作。
