# 文档

本目录按语言和用途存放说明。当前先提供中文。英文和其他语言将使用相同的相对路径，例如 `docs/en/tutorials/README.md` 对应 `docs/zh-CN/tutorials/README.md`。某语言缺少某页时，阅读端回退到中文。

图片等与语言无关的资源放在 [assets](assets/)。

## 语言

| 语言 | 目录 | 状态 |
|---|---|---|
| 简体中文 | [zh-CN](zh-CN/README.md) | 当前正文 |
| English | `en/` | 预留，尚未编写 |

从仓库入口开始：[README.md](../README.md)。

## 分类

| 分类 | 中文目录 | 内容 |
|---|---|---|
| 项目介绍 | [zh-CN/intro](zh-CN/intro/README.md) | 项目做什么、一次运行怎样完成、成果如何核对 |
| 教程 | [zh-CN/tutorials](zh-CN/tutorials/README.md) | 面板教程。控制面板「教程」页读取这一目录 |
| 操作文档 | [zh-CN/ops](zh-CN/ops/README.md) | 安装、启停、排查、面板操作和节点配置 |
| 架构说明 | [zh-CN/architecture](zh-CN/architecture/DESIGN.md) | 运行边界、协作、版本、工具权限和会话 |

Agent 启停面板见 [.agents/skills/proj-ops](../.agents/skills/proj-ops/SKILL.md)。改实现见 [.agents/skills/code-dev](../.agents/skills/code-dev/SKILL.md)。改节点配置见 [.agents/skills/harness-edit](../.agents/skills/harness-edit/SKILL.md)。
