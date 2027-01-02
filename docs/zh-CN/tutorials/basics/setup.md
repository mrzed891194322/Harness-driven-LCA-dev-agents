# 启动面板

准备 Node.js 22 以上版本、npm、uv 和仓库自带的 `config.toml`。Python 项目使用 3.12。完整要求见[安装与启动](../../ops/install.md)。也可以让 Agent 按仓库根目录的 [README](../../../../README.md) 打开项目。

在仓库根目录运行：

```bash
npm start
npm run status
```

按状态输出打开控制面板，默认地址为 `http://127.0.0.1:3000`。打开「项目状态」，确认 TypeScript、Python 等运行环境为就绪。

面板起来之后，继续[配置模型](models.md)。

用 `npm run stop` 停止服务，`npm run restart` 重启。停止前等待任务结束或暂停，并确认结果已经回存。
