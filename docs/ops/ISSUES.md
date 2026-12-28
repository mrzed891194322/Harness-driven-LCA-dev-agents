# 排查故障

| 现象 | 首先核对 |
|---|---|
| 启动或连接失败 | 用 `npm run status` 核对服务目录、端口和 Pi 地址。长路径见[独立开发副本](SERVE_DEV.md)。 |
| 装配失败 | 核对个人扩展与内置定义是否同名、输出类型是否注册、角色能否联系交卷人。运行 `uv run --no-sync python src/scripts/doctor.py`。 |
| 预览过期 | 重新选择项目、资料、输入用途和基线，重新预览。不要强行复用旧预览标识。 |
| 原始资料无法预览 | 原件仍在项目内。核对格式、密码或扫描页，补充可读副本和定位说明。 |
| Agent 停答 | 先看最近事件、拒收原因和有效回执。缺资料可补充后重新运行。不能根据文件存在推断已经交卷。 |
| 数据库超时 | 检查 [openLCA 连接](../guide/tutorial/basics/openlca.md)及库版本，保留未查询状态。 |
| 旧稿写入冲突 | 重读最新修订，只应用仍然必要的改动。不要直接改写主稿或历史文件。 |
| 保存时断线 | 先核对[项目接收记录](../architecture/ARTIFACTS.md)和最后一次回存。新启动不保留旧会话或未回存的临时文件。 |

按运行编号定位 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。界面仅预览最近一轮的最后 300 条事件。工具调用和返回按 `call_id` 关联。分享前检查是否含用户材料，参见[会话排查](../../.agents/skills/code-dev/references/debug.md)。

旧运行器的问题台账保留在 Git 历史中，可用 `git show 2eb0421:docs/ops/ISSUES.md` 回查。
