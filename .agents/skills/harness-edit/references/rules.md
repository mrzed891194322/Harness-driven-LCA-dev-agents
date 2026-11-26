# 编写规则

选择 `harness/rules/{global,lca,delivery}/`。按同目录样例填写 title、description、enabled、order 和 prompt；按需用 inject_when 限定场景。需要逐项裁剪时用现有带 id 的条目格式，节点用 rules_trim 选择被裁剪条目或用 rules_skip 跳过整条规则。

跨规格的红线、业务依据和交付指引放规则里；包专属要求和工具用例分别写入 prompt.md 和 usage.yaml。路由枚举、槽位、必填字段和机器检查由规格定义。改规则后核对实际启用角色的 system/user 快照。
