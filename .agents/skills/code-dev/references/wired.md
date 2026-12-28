# 沿研究任务追踪

1. `planning.resolve` 按 `input_kind` 展开节点。只有 `external` 对应 `prepare.external`。`sources` 可包含表格，`standard` 可绑定旧版。文件后缀和校验结果都不触发临时改道。
2. 预览和正式启动共用计划解析器。启动核对预览标识，取得项目运行锁。宿主重建 `workspace/projects/<pid>/`，按确认范围从 `.local/projects/<pid>/` 装载输入。不要扫描整个资料库来补齐遗漏。
3. `Project.start` 在工作区初始化主稿。转换成功后登记检查点。前景目标原位接手。映射目标使用独立只读清单，只改映射。
4. `runtime.run_node` 处理角色回合。`send` 的收件人由当前 Agent 从允许的联系人中选取。允许有角色未参与。
5. `control.Control` 绑定写权限和交卷人。`read` 记录最近读取的修订，`edit` 通过 JSON Patch 修改。`deliver()` 在写锁下校验、保存和登记回执。拒收只返回错误，不能重新创建工作区。
6. 宿主把成果和记录回存长期库。下载从指定的正式历史生成。排查用 `runs/<run_id>/logs.jsonl`。每次「继续本次运行」也会产生新编号，装载已回存稿和所选资料，从待处理节点入口执行。不要恢复旧会话或遗留文件。
