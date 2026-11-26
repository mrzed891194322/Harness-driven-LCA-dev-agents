# 新建 spec-package/v1

在受控 `harness/specs/<id>/` 中建 `spec.yaml`，声明 id、version、format、delivery、submit 与 checks；在 `prompt.md` 说明工作要求，`usage.yaml` 给出演示。引用 `template/submit.schema.json` 和各产物的 schema、可选 skeleton。每个 outcome 的必填、可选、逃生与转发字段在 manifest 中声明。用 `tests/valid/`、`tests/invalid/` 验证回执和交付边界。

`workspace` 交节点产物，参照 lca-bom、lca-mapping、lca-report；`receipt` 只交回执，参照 orchestrate、review-verdict、exec-handoff；`results` 写专属中间结果供指定消费者读取。包级 `checks/*.py` 入口只读 CheckContext，声明触发出口与 severity；结构、路径或篡改可 block，业务内容覆盖用 warn。派生槽位引用 `render/*.py` 的确定性入口并锁单脚本 SHA-256。

| 不变式 | 核对项 |
| --- | --- |
| I1 完成守卫 | 转入 done 前，在出口效果投影后核验全部输出的门禁和当前批准摘要。 |
| I2 结果隔离 | results 不能覆盖节点交付，也不能有终态边；仅向授权消费者转发。 |
| I3 回执 | receipt 无 delivers、无额外业务写权限；声明 artifacts 时应覆盖节点交付。 |
| I4 可交卷 | 规格出口与本角色出边相交后至少一个启用。 |
| I5 可退出 | 至少一条有出边的 escape；其 checks 只读回执和宿主状态。 |
| I6 写者 | workspace 只绑写者，写者规格须与节点 produces 同源。 |
| I7 回溯 | 保存完整 pending_redo，获批且有载荷才能进入 redo_upstream。 |

保留 outputs_digest、target_digest 和路由 binding_hash；不要增加整个规格包或规则集的内容哈希。
