# 环境准备

准备 Node.js 22 以上版本、npm、uv 和仓库自带的 `config.toml`。Python 项目使用 3.12。本轮在 Linux 验证。原生 Windows 需另装 Git for Windows。完整要求和让 Agent 启动的说法见[安装与启动](../../ops/install.md)。

请在仓库根目录运行以下命令。

```bash
npm start
npm run status
```

启动脚本同步依赖并构建 Pi 运行时。按状态输出打开控制面板，默认地址为 `http://127.0.0.1:3000`。在「设置」配置供应商和凭据，在「LCA 计划」选择全局默认模型。私密信息不要写入计划或上传资料。

前景清单可独立完成。运行建模任务前，请先配置 [openLCA 工作副本](openlca.md)。

用 `npm run stop` 停止本仓库服务，`npm run restart` 重启。停止服务前等待任务结束或暂停，确认已回存。当前不支持崩溃后从原会话精确恢复。
