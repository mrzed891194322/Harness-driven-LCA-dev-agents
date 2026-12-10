# 从 Web 面板运行 LCA

Web 控制面板是用户发起和查看 LCA 的唯一入口。在「设置」中配置模型提供方的凭证，在「计划」页选择工作模式、填写计划、上传资料，并为各 agent 选择模型。预览确认后启动工作流，在「运行」页查看进度，在「结果」页查看交付文件与工作记录。

## 全量与修订

| 计划页模式 | 工作流包 | 计划文件 |
| --- | --- | --- |
| 新工作 | `harness/workflows/full-lca/` | `workspace/artifacts/plan/main_plan.yaml` |
| 修改工作 | `harness/workflows/revise-lca/` | `workspace/artifacts/plan/revise_plan.yaml`，并读取原计划 |

两个工作流都按 BOM、映射、报告的顺序执行。每个节点由编排者派工，写者写产物、审核者审核。修订从已有产物读取输入，将新版输出写到对应的修订路径。

## 模型会话如何执行

FastAPI 把启动请求交给 `src/backend/workflow/` 的工作流服务。宿主加载工作流包、节点产物规格与各 agent 文件，由 `src/backend/workflow/access.py` 计算本轮文件访问范围，将提示词、模型、工具与权限写入会话启动规格。

Worker 由 Python 客户端 `src/backend/pi_client/` 和 Pi SDK 宿主 `src/pi-runtime/` 组成，两者通过 Unix socket 通信。子 agent 用 `mcp__harness_control__send` 回报编排者，编排者用 `mcp__harness_control__deliver` 交付或结束节点；宿主在交付时复检产物，不过则送回编排者。有关规格和工具的装配位置，见[配置一次 LCA 工作流](harness.md)。

## 在仓库根目录管理面板

| 命令 | 用途 |
| --- | --- |
| `npm run status` | 查看面板状态、访问地址及服务进程 |
| `npm start` | 同步依赖、构建 pi-runtime 并启动面板 |
| `npm run dev` | 使用已就绪的依赖和构建产物启动面板 |
| `npm run stop` | 关闭面板服务 |
| `npm run restart` | 依次停止并重新启动面板 |

查看状态和运行记录可直接使用正在运行的面板。计划预览、逐角色配置与工作记录的入口见 [GUI 说明](../../architecture/GUI.md)。
