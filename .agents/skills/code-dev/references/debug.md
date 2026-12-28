# 定位某次会话

在 `.local/projects/<项目>/` 内，先核对 `runs/current.json` 和 `runs/<运行>/plan.json`。角色与节点位置应来自同一次运行。日志含研究资料，分享前脱敏。

1. 在 `runs/<运行>/nodes/<执行标识>/` 对照 `cursor.json`、`turns/<回合>/context.json` 和角色会话记录。游标仅在产生相应动作后存在。
2. 查看 `rejected.jsonl` 的错误、`accepted.json` 的动作和 `closed` 标记。`send` 只证明消息已接收。`pause` 记录等待的资料。停答和文件存在都不证明工作完成。
3. 转换或正式接收以后，在 `records/<执行标识>/receipt.json` 对照主文件、工作修订、摘要及 `checkpoint`。断线后先检查该记录，避免二次提交。
4. 若工具不见，核对 `control.descriptors`、`pi.business_bindings`、实际权限和 Pi 回合上下文。不要用全局通配符绕过角色限制。
