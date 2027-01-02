# 第一次使用

第一次使用时，先把面板打开，再配好模型。只有建模或查库时才需要打开 openLCA。然后选一个节点，上传资料，预览后运行，最后在结果页核对成果。

每次只运行一个节点。内置节点是前景清单、LCA 建模与计算、贡献分析与敏感性分析。

## 整体顺序

1. [启动面板](basics/setup.md)。确认「项目状态」里的运行环境就绪。

![项目状态里的运行环境、模型可用性和 LCA 工具](images/first-use/01-status.png)

2. [配置模型](basics/models.md)。在「设置」写入供应商凭据，再在「LCA 计划」的「智能体设置」里选择全局默认模型。

![设置中的 Provider 配置](images/first-use/02-models.png)

![LCA 计划的智能体设置和全局默认模型](images/first-use/02-default-model.png)

3. 如果这次要建模或查背景库，先[打开 openLCA](basics/openlca.md)。只做前景清单时可以跳过这一步。

![在 openLCA 中打开 IPC Server](images/openlca-ipc.png)

4. 打开「LCA 计划」，选择任务类型，填写计划，上传或粘贴资料。

![填写前景清单计划](images/first-use/04-plan-filled.png)

![上传或粘贴本次资料](images/first-use/04-inputs.png)

5. 预览节点、模型和权限后运行。

![预览任务时核对节点、资料和角色](images/first-use/05-preview.png)

6. 在「运行详情」查看过程，在「结果浏览」核对数量、单位、来源和缺口。

![运行详情页](images/first-use/06-runs.png)

![结果浏览页](images/first-use/06-results.png)

请通过面板上传和选择资料。不要把原件直接放进工作区。

## 按手头资料选节点

| 你手上有什么 | 选择 |
|---|---|
| 论文、台账、粘贴的记录 | 前景清单 |
| 已有清单或原始资料，需要建立产品系统 | LCA 建模与计算 |
| 需要判断主要来源或考察变动 | 贡献分析与敏感性分析 |

第一次可以先做[一条前景清单](study/foreground.md)。各页面分别做什么，见[控制面板总览](panel/overview.md)。补料、修订和建模见[补料、修订与建模](panel/run-lca.md)。

修改节点、岗位或工作流的教程以后再补。当前配置位置见[配置一个节点](../ops/harness.md)。
