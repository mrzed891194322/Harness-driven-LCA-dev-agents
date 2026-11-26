---
name: code-dev
description: 修改 Web 控制面板、启动、编排、会话权限、进度或结果展示时，沿同一次运行定位实现并验证上下游契约。
---

# 修改项目代码

从用户操作开始定位。面板 → FastAPI → 计划服务 / 工作流服务 → 外层队列 → 节点 LangGraph → 规格双端门禁与单实例 Pi 会话 → 结构化事件和产物 → 面板。跨层修改用同一 run、node、revision 和 attempt 核对输入与输出。

| 当前问题 | 读哪份参考 |
| --- | --- |
| 页面或后端入口在哪 | [模块地图](references/locate.md) |
| 改动影响哪条已接通链路 | [运行链路](references/wired.md) |
| 判断现有能力与缺口 | [界面边界](references/gaps.md) |
| 某轮工具、注入或交卷异常 | [会话调试](references/debug.md) |
| 准备改代码或选择回归命令 | [开发约束](references/constraints.md) |
