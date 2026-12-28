# 环境准备

在 Linux 或 macOS 上准备 Node.js 22 以上版本、npm、uv 和仓库自带的 `config.toml`。Python 项目使用 3.12。服务的项目锁依赖 POSIX，Windows 用户可在 WSL 的 Linux 文件系统中部署。

请在仓库根目录运行以下命令。

```bash
npm start
npm run status
```

启动脚本同步依赖并构建 Pi 运行时。按状态输出打开控制面板，默认地址为 `http://127.0.0.1:3000`。在「设置」配置可用的模型和凭据。私密信息不要写入计划或上传资料。

前景清单可独立完成。背景映射需要查询数据库时，先配置 [openLCA](openlca.md)。

用 `npm run stop` 停止本仓库服务，`npm run restart` 重启。研究任务需要中断时，先在「运行详情」中暂停。
