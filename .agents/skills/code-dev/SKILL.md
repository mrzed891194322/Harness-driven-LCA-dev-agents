---
name: code-dev
description: 修改 LCA 工作区隔离、装载与回存、运行日志、计划、输入绑定、LangGraph 协作、Pi 权限、提交或下载时定位实现并离线验证。
---

# 开发 LCA 工作区

先确认用户操作、项目 ID、工作流、输入用途和目标。处理运行问题时，用同一运行 ID、节点位置、角色和工作修订核对上下游。区分调用被拒、回合结束、工作稿回存和正式交付。

`.local/projects/<pid>/` 保存长期档案。`workspace/projects/<pid>/` 只承载该项目当前任务的工作文件。改动两者之间的数据流时先读[工作区与归档](../../../docs/zh-CN/architecture/ARTIFACTS.md)，覆盖清空范围、读权限、回存与历史版本四类检查。

| 需要 | 参考 |
|---|---|
| 定位实现 | [模块地图](references/locate.md) |
| 改工作流与交卷 | [运行链路](references/wired.md) |
| 找界面和行为边界 | [界面边界](references/gaps.md) |
| 排查 Pi 会话与消息 | [会话调试](references/debug.md) |
| 选回归用例 | [离线验证](references/constraints.md) |
