# Harness-driven LCA

研究者在同一个项目中建立前景清单或做背景映射。每轮选择一个业务目标，可以从零开始，也可以基于正式版本修订。工作流会调整计划字段、资料用途、可用角色和交付类型。

## 运行

安装 [uv](https://docs.astral.sh/uv/)、Node.js 22+ 和 npm。使用 Python 3.12。在仓库根执行以下命令。

```bash
npm start
npm run status
npm run doctor
```

打开 [本地面板](http://127.0.0.1:3000)，在设置中配置模型。在需要检索背景库时，打开目标数据库并启用 openLCA Desktop IPC。用 `npm run stop` 停止。详见[安装与检查](docs/guide/lang_CN/env_setup.md)。

## 第一轮研究

1. 选择项目和工作流。前景清单填写研究对象与计量基准，背景映射选择数据库并绑定清单。
2. 选择输入用途。原始文献或补充证据直接交给业务节点。外部非标准数据先经过 `normalize-foreground`。已有标准清单可直接绑定。可粘贴片段、混选多份文件或导入多表数据，无法提取文字时保留原件并提示补充。
3. 预览实际节点、岗位、模型、权限和提示后启动。获准的作者修改同一份工作稿。指定交卷人调用 `deliver()`，服务验证当前稿并出具回执。
4. 查看版本、来源、缺口与变更。可以暂停补充、从旧版继续或下载包含成果与清单的 ZIP。结构通过仍需研究者复核事实与适用性。

## 定义和存储

| 入口 | 职责 |
|---|---|
| [workflows](harness/workflows) | 目标、计划字段与可选转换 |
| [nodes](harness/nodes) | 输入、主稿、Agent 分工、联系人和唯一交卷人 |
| [schemas](harness/schemas) | 前景清单、映射和证据结构 |
| [tools](harness/tools) | 受限 MCP 业务操作及 openLCA |
| [backend/lca](src/backend/lca) | 装配、调度、Pi 权限、控制服务及版本 |

个人配置在 `.local/harness/`，项目资料、工作稿和版本在 `.local/projects/`，个人提示在 `.local/prompts/`。这些目录不进 Git。请先备份旧项目，按资料用途导入。当前版本不自动迁移旧工作区，也不自动串联建模、计算、敏感性分析与报告。

[面板教程](docs/guide/tutorial/README.md) · [维护文档](docs/README.md) · [自定义节点和工具](.agents/skills/harness-edit/SKILL.md) · [离线测试](src/tests/README.md)
