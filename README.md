# Harness-driven LCA

这是一个带 Web 面板的生命周期评价工作台。你选定一个研究节点、上传资料，由 Agent 按该节点的结构和权限协作，交付可核对的成果。

内置三个研究节点：前景清单、LCA 建模与计算、贡献分析与敏感性分析。每次只运行一个节点。

文档入口：[中文文档](docs/zh-CN/README.md) · [文档总目录](docs/README.md)

## 基础需求

| 项目 | 要求 |
|---|---|
| 系统 | 本轮在 Linux 验证。macOS 和原生 Windows 尚未回归。Windows 请另装 Git for Windows。 |
| 软件 | Git、[uv](https://docs.astral.sh/uv/)、Node.js 22+、npm。Python 使用 3.12。 |
| 模型 | 一个可用的模型供应商账号。凭据在面板「设置」中配置。 |
| 数据库 | 只做前景清单时可以不连库。建模或查库时，打开 openLCA Desktop 中的目标数据库并启用 IPC。 |

缺 `uv` 或 Node.js 时需要你自己安装。详细步骤见[安装与启动](docs/zh-CN/ops/install.md)。

## 让 Agent 配环境并启动

把本仓库交给 Cursor 或其他编程 Agent，直接说：

```text
请按 README.md 和 .agents/skills/proj-ops/SKILL.md 检查环境、同步依赖并启动控制面板。
不要安装 uv，也不要改我的全局配置。缺 uv 或 Node.js 时告诉我怎么安装。
启动后执行 npm run status 和 npm run doctor，并告诉我面板地址。
```

Agent 应先读 [AGENTS.md](AGENTS.md)，再按 [项目运维说明](.agents/skills/proj-ops/SKILL.md) 操作。面板已在运行时沿用当前实例。

## 自己启动

在仓库根目录执行：

```bash
npm start
npm run status
npm run doctor
```

`npm start` 会同步依赖、构建运行时并启动面板。地址以 `npm run status` 的输出为准，默认是 [http://127.0.0.1:3000](http://127.0.0.1:3000)。停止用 `npm run stop`，重启前先确认没有任务在跑。

打开面板后：

1. 在「设置」配置模型供应商和凭据。
2. 在「LCA 计划」选择默认模型。
3. 需要查库时，先打开 openLCA 目标库并核对 IPC。

## 跑第一轮

1. 选择项目和节点。前景清单填写研究对象与计量基准。建模还要填写参考产品、系统边界和当前数据库全名。
2. 上传文件或粘贴文本。已有成果 JSON 也按普通资料处理。
3. 预览节点、岗位、模型、权限和提示后启动。
4. 在成果页核对数量、单位、来源和缺口。结构通过后，仍需研究者复核事实是否成立。

建模会向当前打开的 openLCA 数据库新增对象。启动前核对活动库和 IPC 地址。详见[建模准备](docs/zh-CN/tutorials/basics/openlca.md)。

## 接着看

| 你想做的事 | 去这里 |
|---|---|
| 了解项目做什么 | [项目介绍](docs/zh-CN/intro/README.md) |
| 按页面完成一次研究 | [教程](docs/zh-CN/tutorials/README.md) |
| 安装、启停、排查、改节点配置 | [操作文档](docs/zh-CN/ops/README.md) |
| 改运行实现或工具权限 | [架构说明](docs/zh-CN/architecture/DESIGN.md) |
| 自定义节点和岗位 | [Harness 编辑说明](.agents/skills/harness-edit/SKILL.md) |
