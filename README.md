# Harness-driven LCA

研究者在同一个项目中建立前景清单或做背景映射。每轮选择一个目标，直接提交资料或复用已有标准清单。节点决定计划字段、资料用途、可用角色和交付类型。

## 运行

安装 [uv](https://docs.astral.sh/uv/)、Node.js 22+ 和 npm。使用 Python 3.12。在仓库根执行以下命令。

```bash
npm start
npm run status
npm run doctor
```

打开 [本地面板](http://127.0.0.1:3000)，在设置中配置模型供应商和凭据，在计划页选择默认模型。在需要检索背景库时，打开目标数据库并启用 openLCA Desktop IPC。用 `npm run stop` 停止。详见[安装与检查](docs/guide/lang_CN/env_setup.md)。

## 第一轮研究

1. 选择项目和节点。前景清单填写研究对象与计量基准，背景映射填写目标数据库和选择要求。
2. 默认选「直接使用资料」，勾选本次需要的文件，可混选 Excel、文献和粘贴文本。选择「复用标准清单」时指定标准 JSON，映射也可指定项目内已交付的前景版本。每次预览只列出目标节点。
3. 预览实际节点、岗位、模型、权限和提示后启动。获准的作者修改同一份工作稿。指定交卷人调用 `deliver()`，服务验证当前稿并出具回执。
4. 查看版本、来源、缺口与变更。可下载包含成果与版本清单的 ZIP。面板暂时锁定修订功能，仍可为未完成的运行补料。结构通过仍需研究者复核事实与适用性。

## 读资料与交付

- [文件阅读工具](harness/tools/file_reader/README.md)支持按页读 PDF、关键词定位、表格版面、原页图像和局部放大。只读文字的模型无法使用原页图像。本版不执行 OCR。岗位没有文件路径访问权限。
- [计算工具](harness/tools/calculation/README.md)支持直接输入算式、传变量或换算同量纲单位。连续运算可凭回执使用上一步的精确值。核对正式交付时，查看版本清单 `manifest.json` 中的 [calculations](docs/architecture/ARTIFACTS.md#计算回执)，区分试算与实际采用的结果。
- 新前景清单使用 [foreground@5](harness/schemas/foreground.json)。[原件读数与修正](docs/architecture/ARTIFACTS.md#原件读数和修正)分开保存。独立流、汇总和分项按交付基准计量，参数可保留速率。逐级选总量或分项。原始台账流和参数只供核算。跨行计算可直接传行 ID。旧版 @1、@2、@3、@4 仍可只读映射。
- 映射计划可选单元过程（U）、系统过程（S）或不限。若限定类型，只有供方回执类型相符才可计入。库名与版本仍需人工核实。
- Schema Editor 按授权读写主稿。遇到权限限制时，由 Agent 决定是否请同事协助。[映射工具](docs/architecture/MCP_TOOLS.md)区分记录、补候选、选择、暂缓和汇总。复核按需发起。[交接与预算](docs/architecture/WORKFLOW_DESIGN.md)说明未收到交接回执时的处理。
- 新映射按 [mapping@4](harness/schemas/mapping.json) 交付。保留原量与供方计量口径，按过程和流核对查库回执，按公式和结果核对计算回执。可通过 [按行填报工具](docs/architecture/MCP_TOOLS.md) 直接选择原件读数与本轮回执。结果页区分可计入量、边界覆盖、暂缓及排除项。服务不可达时保留待核。见[映射规则](docs/architecture/ARTIFACTS.md#背景映射交付)。
- [控制操作](docs/architecture/MCP_TOOLS.md)支持按行读取和字节限长分页。复核意见另存于回执，按修订核对。模型无法读到资料时应纠正参数或说明缺口。

## 每次运行与调试

- 宿主先重建 `workspace/projects/<pid>/`，只装入本轮所选资料、必要结构和指定的输入。角色读取获准的资料副本，经控制工具编辑同一主稿。结束后，宿主将研究记录和成果回存 `.local/projects/<pid>/`。
- **「继续本次运行」会启动新一轮。** 系统分配新运行编号，重新装载已回存稿和选定材料，包括补充资料与说明，从待处理节点的入口开始。旧会话和临时文件不会恢复。
- 在「运行详情」记录运行编号。按编号查 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。面板仅预览最近一次运行的最后 300 条事件，长期日志保留完整时间线。
- 本机实测请按[外部测试包说明](src/tests/cases/foreground/README.md)操作。支持 ZIP 及已解压目录，`--run --collect` 在本机另存精简调试包。论文、案例和测试包均在仓库外。分享前先检查日志中的研究数据。详见[工作区与归档](docs/architecture/ARTIFACTS.md)。

## 定义和存储

| 入口 | 职责 |
|---|---|
| [nodes](harness/nodes) | 每个节点自带计划字段、输入、主稿类型、入口、公共提示及各 Agent 的配置 |
| [公共提示](harness/public/common.md) | 全员共享的证据、协作和异常处理约定 |
| [schemas](harness/schemas) | 前景清单、映射和证据结构 |
| [tools](harness/tools) | PDF 阅读、计算与换算、openLCA 查询 |
| [backend/lca](src/backend/lca) | 装配、调度、Pi 权限、控制服务及版本 |

同一节点可单人完成，也可多人协作。按[节点配置说明](docs/guide/lang_CN/harness.md)修改成员、提示词和工具。只有挂载相应操作才可写稿、复核或交卷。面板预览本次实际操作，联系顺序由 Agent 决定。

个人配置在 `.local/harness/`，常用提示在 `.local/prompts/`。Git 只跟踪本机目录中的[占位说明](.local/README.md)。请先备份旧项目，按资料用途导入。当前版本不自动迁移旧工作区，也不自动串联建模、计算、敏感性分析与报告。

[面板教程](docs/guide/tutorial/README.md) · [维护文档](docs/README.md) · [自定义节点和工具](.agents/skills/harness-edit/SKILL.md) · [离线测试](src/tests/README.md)
