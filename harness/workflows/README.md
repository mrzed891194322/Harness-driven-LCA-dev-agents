# 选择任务

[前景清单](foreground.yaml) 与 [背景映射](mapping.yaml) 各自定义目标和计划字段。工作流引用独立节点。用户明确选中 `external` 才展开 `prepare.external`，最多增加一个转换节点。文件的扩展名、条数和校验拒收均不会触发自动派工。

`sources` 表示交给前景清单节点的证据。`standard` 表示已知结构的基线或映射的只读清单输入。已有版本需指明版本号。外部多份非标准数据请选 `external`。

参见[交接协议](../../docs/architecture/WORKFLOW_DESIGN.md) 与[个人扩展](../../.agents/skills/harness-edit/references/workflow.md)。
