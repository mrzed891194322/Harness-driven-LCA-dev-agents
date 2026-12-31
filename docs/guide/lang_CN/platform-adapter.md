# 使用 Web 面板

从[环境说明](env_setup.md)启动，按[示例](../tutorial/README.md)选项目和任务。用户确认输入与权限后，FastAPI 冻结本轮计划，Python 依次运行节点。每个节点内部由 LangGraph 传递角色消息，Pi 负责执行模型和工具调用。

缺资料时，从运行页补充后启动新一轮。重新装入已回存的工作稿后从待处理节点入口执行。正式成果可查看与下载，面板可从前景清单或建模正式版进入修订。详见[运行与修订](../tutorial/panel/run-lca.md)。

开发者可查看[会话权限与记录](../../architecture/PI_SESSION_INJECTION.md)和[版本保存](../../architecture/ARTIFACTS.md)。
