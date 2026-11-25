# 文档索引

本目录按用途分四块；现行架构以 `architecture/` 为准。过期文可放本机 `archive/`（不进 git）。

| 目录 | 用途 |
|------|------|
| [architecture/](architecture/) | 现行设计：布局、工作流、产物、交付主 agent、MCP、会话注入、GUI |
| [guide/](guide/) | 教程（`tutorial/`）与中文环境/适配说明（`lang_CN/`） |
| [ops/](ops/) | 运行中问题台账、单根主仓 serve（WT 可选）、待办 |
| [integration/](integration/) | v2.1 统一 spec 实施整合与已验收阶段决定 |
| `archive/` | 过期文（本机保留，**不进 git**） |
| [assets/](assets/) | 图片等静态资源 |

## 常用入口

- 布局与契约：[`architecture/DESIGN.md`](architecture/DESIGN.md)
- 工作流引擎：[`architecture/WORKFLOW_DESIGN.md`](architecture/WORKFLOW_DESIGN.md)
- 产物与 revise：[`architecture/ARTIFACTS.md`](architecture/ARTIFACTS.md)
- 交付 / 主 agent：[`architecture/DELIVERY_PRIMARY_AGENT.md`](architecture/DELIVERY_PRIMARY_AGENT.md)
- 问题台账：[`ops/ISSUES.md`](ops/ISSUES.md)
- serve（单根主仓；WT 可选）：[`ops/SERVE_DEV.md`](ops/SERVE_DEV.md)
- 入门教程：[`guide/tutorial/README.md`](guide/tutorial/README.md)
- 环境安装：[`guide/lang_CN/env_setup.md`](guide/lang_CN/env_setup.md)

迁移对照见 [`ops/DOC_RESTRUCTURE.md`](ops/DOC_RESTRUCTURE.md)。
