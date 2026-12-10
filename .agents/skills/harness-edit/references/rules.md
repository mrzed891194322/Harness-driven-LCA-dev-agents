# 编写规则

选择 `harness/rules/{global,lca,delivery}/`。按同目录样例填写 title、description、enabled、order 和 prompt；按需用 inject_when 限定场景。需要逐项裁剪时用现有带 id 的条目格式，节点用 rules_trim 选择被裁剪条目或用 rules_skip 跳过整条规则。

跨规格的红线、业务依据和交付指引放规则里；产物 spec 的专属要求写在它的 `prompt.md`。出口与通讯字段由宿主和通讯 spec 定义，产物 spec 只管槽位与 checks。改规则后用 `src/scripts/dev/snapshot_prompts.py --out <tmp> --check` 核对各 agent 的 system/user 快照。
