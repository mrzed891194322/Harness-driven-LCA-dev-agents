# Harness-driven LCA

每次选一个节点。内置三个研究节点，分别为前景清单、LCA 建模与计算、贡献分析与敏感性分析。节点配置决定计划字段、岗位和授权，输出 Schema 决定本次交付结构。

## 运行

安装 [uv](https://docs.astral.sh/uv/)、Node.js 22+ 和 npm。使用 Python 3.12。在仓库根执行以下命令。

```bash
npm start
npm run status
npm run doctor
```

打开 [本地面板](http://127.0.0.1:3000)，在设置中配置模型供应商和凭据，在计划页选择默认模型。在需要检索背景库时，打开目标数据库并启用 openLCA Desktop IPC。用 `npm run stop` 停止。详见[安装与检查](docs/zh-CN/ops/install.md)。

## 第一轮研究

1. 选择项目和节点。前景清单填写研究对象与计量基准，建模填写参考产品、系统边界和当前打开的数据库全名。
2. 直接勾选所需文件或粘贴文本。已有成果 JSON 也作为普通资料。上传不校验业务结构，不自动选择历史版本，也不触发其他节点。
3. 预览实际节点、岗位、模型、权限和提示后启动。获准的作者修改同一份工作稿。指定交卷人调用 `deliver()`，服务验证当前稿并出具回执。
4. 查看版本、来源、缺口与变更。可下载包含成果与版本清单的 ZIP。面板可从已有项目的前景清单或建模正式版进入修订，仍可为未完成的运行补料。结构通过仍需研究者复核事实与适用性。

## 计算与分析

- [LCA 建模与计算](harness/nodes/model/node.yaml) 直接读取所选资料或现有前景清单，匹配背景供方，建立前景过程与产品系统，回读各工序的实际交换和连接并求解基准 LCI。填写影响评价方法 UUID 时同时计算该方法的指标。
- [贡献分析与敏感性分析](harness/nodes/impact_analysis/node.yaml) 可分别或同时执行。输入可以是上次导出的成果和额外因子、直接贡献表、成对情景或一个可重算的产品系统。只有总量时应说明缺少的证据。
- **建模会向 openLCA 新增对象。** 建模直接使用 openLCA 当前打开的数据库。启动前请在 openLCA 桌面端核对活动数据库和 IPC 地址，并确认计划中填写的数据库全名与之一致。连接成功不能确认活动库身份。写入中断后先核查创建记录。详见[建模准备](docs/zh-CN/tutorials/basics/openlca.md)。

任务是否完成以所选计划为准。只有部分证据时可交付已核查部分并列明缺口。结果页区分全量、已覆盖小计、局部情景与复核对应的稿件版本。详见[部分交付与计划范围](docs/zh-CN/architecture/ARTIFACTS.md#部分交付与计划范围)。

前景行、映射计量和计算分析可以沿用本轮工具回执。分析支持直接根据因子与活动量，或现有求解回执，生成可核查的主稿。详见[从依据填写主稿](docs/zh-CN/architecture/MCP_TOOLS.md#从依据填写主稿)。展示小数位不改变后续计算，见[计算精度与结果验收](docs/zh-CN/architecture/ARTIFACTS.md#计算精度与结果验收)。

## 读资料与交付

- [文件阅读工具](harness/tools/file_reader/README.md)支持按页读 PDF、关键词定位、表格版面、原页图像和局部放大。只读文字的模型无法使用原页图像。本版不执行 OCR。岗位没有文件路径访问权限。
- 角色可用 [workflow.help](docs/zh-CN/architecture/MCP_TOOLS.md#按需查手册) 按需查阅 Schema Editor 和 Calculation 的操作示例。目录随本次授权变化，手册正文按主题加载。
- [计算工具](harness/tools/calculation/README.md)支持直接输入算式、传变量或换算同量纲单位。连续运算可凭回执使用上一步的精确值。核对正式交付时，查看版本清单 `manifest.json` 中的 [calculations](docs/zh-CN/architecture/ARTIFACTS.md#计算回执)，区分试算与实际采用的结果。
- 新前景清单使用 [foreground@5](harness/schemas/foreground.json)。[原件读数与修正](docs/zh-CN/architecture/ARTIFACTS.md#原件读数和修正)分开保存。独立流、汇总和分项按交付基准计量，参数可保留速率。逐级选总量或分项。原始台账流和参数只供核算。跨行计算可直接传行 ID。历史版本可下载，上传后按普通资料处理。
- 建模计划可选单元过程（U）、系统过程（S）或不限。若限定类型，只有供方回执类型相符才可计入。库名与版本仍需人工核实。
- Schema Editor 按授权读写主稿。遇到权限限制时，由 Agent 决定是否请同事协助。[映射工具](docs/zh-CN/architecture/MCP_TOOLS.md)区分记录、补候选、选择、暂缓和汇总。复核按需发起。[交接与预算](docs/zh-CN/architecture/WORKFLOW_DESIGN.md)说明未收到交接回执时的处理。
- [model@1](harness/schemas/model.json) 将供方、工序、连接、回读与求解结果保存在同一份主稿。保留原量与供方计量口径，按过程和流核对查库回执，按公式和结果核对计算回执。可通过 [按行填报工具](docs/zh-CN/architecture/MCP_TOOLS.md) 直接选择原件读数与本轮回执。结果页区分可计入量、边界覆盖、暂缓及排除项。服务不可达时保留待核。见[映射规则](docs/zh-CN/architecture/ARTIFACTS.md#背景映射交付)。
- [控制操作](docs/zh-CN/architecture/MCP_TOOLS.md)支持按行读取和字节限长分页。交卷人主动交接后，若主稿未变，可直接提交。复核后改稿可重新送审，或用 `deliver(unreviewed_reason="具体理由")` 说明为何直接提交未复核的新版。复核意见按版本归档。结果页分开显示采用、辅助和未能核实的计算回执。模型无法读到资料时应纠正参数或说明缺口。

## 每次运行与调试

- 宿主先重建 `workspace/projects/<pid>/`，只装入本轮所选资料、必要结构和指定的输入。角色读取获准的资料副本，经控制工具编辑同一主稿。结束后，宿主将研究记录和成果回存 `.local/projects/<pid>/`。
- **「继续本次运行」会启动新一轮。** 系统分配新运行编号，重新装载已回存稿和选定材料，包括补充资料与说明，从待处理节点的入口开始。旧会话和临时文件不会恢复。
- 在「运行详情」记录运行编号。按编号查 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。面板仅预览最近一次运行的最后 300 条事件，长期日志保留完整时间线。
- 本机实测请按[外部测试包说明](src/tests/cases/foreground/README.md)操作。支持 ZIP 及已解压目录，`--run --collect` 在本机另存精简调试包。论文、案例和测试包均在仓库外。分享前先检查日志中的研究数据。详见[工作区与归档](docs/zh-CN/architecture/ARTIFACTS.md)。

## 定义和存储

| 入口 | 职责 |
|---|---|
| [nodes](harness/nodes) | 每个节点自带计划字段、输入、主稿类型、入口、公共提示及各 Agent 的配置 |
| [公共提示](harness/public/common.md) | 全员共享的证据、协作和异常处理约定 |
| [schemas](harness/schemas) | 前景清单、建模、分析和证据结构 |
| [tools](harness/tools) | PDF 阅读、计算与换算、openLCA 查询及建模求解 |
| [backend/lca](src/backend/lca) | 装配、调度、Pi 权限、控制服务及版本 |

同一节点可单人完成，也可多人协作。按[节点配置说明](docs/zh-CN/ops/harness.md)修改成员、提示词和工具。只有挂载相应操作才可写稿、复核或交卷。面板预览本次实际操作，联系顺序由 Agent 决定。

个人配置在 `.local/harness/`，常用提示在 `.local/prompts/`。Git 只跟踪本机目录中的[占位说明](.local/README.md)。请先备份旧项目，按资料用途导入。当前版本不自动迁移旧工作区，也不自动启动下一个节点。

[面板教程](docs/zh-CN/tutorials/README.md) · [维护文档](docs/README.md) · [自定义节点和工具](.agents/skills/harness-edit/SKILL.md) · [离线测试](src/tests/README.md)
