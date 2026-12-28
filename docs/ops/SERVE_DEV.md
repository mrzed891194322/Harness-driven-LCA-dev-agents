# 运行与开发副本

在仓库根目录使用 `npm start` 启动，`npm run status` 核对服务，`npm run stop` 停止。依赖已准备好的开发副本也可使用 `npm run dev -- --foreground`。启动、停止和重启应针对同一个工作目录。

## 独立验证

需要避免干扰正在使用的服务时，可在单独检出目录或 Git worktree 中开发。保留独立的 `.local/`、`workspace/`、连接地址和端口。切勿让两个副本共用项目工作区。在该目录检查配置并运行以下示例。

```bash
export GUI_API_PORT=8810
export GUI_WEB_PORT=3010
npm start
npm run status
```

访问 `http://127.0.0.1:3010`，API 健康检查为 `http://127.0.0.1:8810/api/health`。如遇 Unix socket 路径过长，使用短路径的私有目录和唯一的 `PI_RUNTIME_SOCKET`。保留原服务的运行文件。

凭据由各副本的本地设置管理。不要用另一副本的整个凭据目录覆盖现有配置。离线验证使用临时项目与模拟服务，无需复制个人资料或凭据。详见[环境与验证](../guide/lang_CN/env_setup.md)。
