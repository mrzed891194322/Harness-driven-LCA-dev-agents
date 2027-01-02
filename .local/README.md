# 本机数据

初次检出时这里只包含这份说明。服务按需要创建下列文件和目录。Git 仅跟踪仓库根目录的 `.local/README.md`。不要把密钥、日志、用户材料或案例数据写入本文件。

| 位置 | 何时创建，保存什么 |
|---|---|
| `credentials/` | 配置模型供应商或登录后保存认证信息，例如 `pi-auth.json`。自定义模型配置可能生成 `pi-models.json`。 |
| `model_profiles.json`、`workflow-models.json` | 设置自定义模型档案、保存默认模型或思考档位时写入。 |
| `harness/` | 新建个人工作流、节点、Schema 或 MCP 工具时使用，目录层级与共享的 `harness/` 相同。 |
| `prompts/` | 在计划页保存常用提示后生成。 |
| `run/`、`logs/` | 面板启动后保存进程、通信地址与服务日志。 |
| `runs/`、`diagnostics/` | Pi 的其他会话或诊断选项可能生成此类记录。研究任务的主日志按项目和运行编号保存。 |
| `projects/<pid>/project.json` | 面板为项目保存的显示名称。内部目录仍用项目 ID。 |
| `projects/<pid>/sources/` | 上传或粘贴时保存原件及其名称、备注、摘要。再次运行可以选用。 |
| `projects/<pid>/runs/<run_id>/` | 启动任务后记录计划、状态和本次研究日志 `logs.jsonl`。 |
| `projects/<pid>/current/`、`projects/<pid>/states/` | 回存的主稿及其修订、归属、摘要等状态信息。 |
| `projects/<pid>/openLCA.json` | 宿主按运行记录本项目建模创建的前景对象、待核意图和回读状态。单纯引用的背景对象不登记。清单不能单独授权删除。 |
| `projects/<pid>/records/`、`projects/<pid>/history/` | 回存的节点记录、编辑、检查点和正式版本。正式版本可下载或作为下次修订起点。 |

## 查找某次实验

在「运行详情」记下项目 ID 和运行编号。完整时间线位于 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。GUI 只预览最近一次运行的最后 300 条事件。查看进程故障用 `.local/logs/`。项目归档内的 `runs/current.json` 标识最近一次任务。点击「继续本次运行」将分配新编号，可以从新日志的 `run_start` 事件查到上次编号。

宿主将本次所选材料装入 `workspace/projects/<pid>/`。这个工作区在每次启动前重建，请勿在其中长期存放资料。需要保留整个项目时，确认任务结束且已回存，再备份相应的 `projects/<pid>/`。分享前先检查日志、上下文和研究材料中的敏感内容，尤其不要发送整个 `.local/`。

见[工作区与归档](../docs/zh-CN/architecture/ARTIFACTS.md)和[项目说明](../README.md)。

使用前景试跑脚本的 `--collect` 选项后，`diagnostics/<pid>_<run_id>.zip` 保存筛选日志和调试摘要，正式交卷另含成果与回执。完整长期记录留在项目内。
