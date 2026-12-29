# LCA Harness 文档

| 读者 | 从这里开始 |
|---|---|
| 研究者 | [面板教程](guide/tutorial/README.md) · [使用已有资料与修订](guide/tutorial/panel/run-lca.md) |
| 实验和调试 | [外部测试包说明](../src/tests/cases/foreground/README.md) · [本机目录](../.local/README.md) · [日志排查](../.agents/skills/code-dev/references/debug.md) |
| 本地部署 | [安装与环境](guide/lang_CN/env_setup.md) · [服务与备用端口](ops/SERVE_DEV.md) · [排查问题](ops/ISSUES.md) |
| 配置作者 | [定义的位置](guide/lang_CN/harness.md) · [个人扩展示例](../.agents/skills/harness-edit/references/workflow.md) |
| 维护者 | [开发待办](ops/TODO.md) · [三层职责](architecture/DESIGN.md) · [节点内协作](architecture/WORKFLOW_DESIGN.md) · [共享主稿与版本](architecture/ARTIFACTS.md) |
| 工具开发者 | [MCP 权限](architecture/MCP_TOOLS.md) · [Pi 上下文](architecture/PI_SESSION_INJECTION.md) |

本版内置前景清单和背景映射，每次选择一个业务目标。默认将资料直接交给目标节点，也可显式绑定标准清单。更早的实现记录和工作流模板可在提交 `2eb0421` 中查阅。已有用户成果应先备份再按输入用途导入。
