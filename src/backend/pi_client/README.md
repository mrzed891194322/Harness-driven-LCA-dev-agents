# Pi 客户端

[角色启动与执行](../lca/pi.py)通过 [process.py](process.py) 中的 `shared_runtime` 获取客户端。默认连接项目唯一的 Pi 运行时，按角色和回合创建会话、运行工具并释放会话。服务的进程环境由 [env.py](env.py) 生成。Linux 和 macOS 默认用 Unix 套接字，Windows 用本机回环 TCP。`PI_RUNTIME_SOCKET` 可覆盖默认地址。

持久的研究运行记录见[工作区与归档](../../../docs/zh-CN/architecture/ARTIFACTS.md)。控制面板保留有限的事件预览，按调用标识排查工具返回时读取指定轮次的 `logs.jsonl`。
