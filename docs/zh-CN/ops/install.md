# 安装与启动

本轮在 Linux 验证。macOS 和原生 Windows 尚未回归。Windows 请另装 Git for Windows。请安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)、Node.js 22+ 和 npm。Python 版本由 `.python-version` 指定。仓库根目录保留 `config.toml`。

## 先准备这些

```bash
uv --version
node --version
npm --version
```

缺少 `uv` 时，按上面的官方安装说明自行安装。Agent 不会代装 `uv`，也不会改你的全局配置。

## 让 Agent 配环境

在仓库里对编程 Agent 说：

```text
请按 README.md 和 .agents/skills/proj-ops/SKILL.md 检查环境、同步依赖并启动控制面板。
不要安装 uv，也不要改我的全局配置。缺 uv 或 Node.js 时告诉我怎么安装。
启动后执行 npm run status 和 npm run doctor，并告诉我面板地址。
```

Agent 应先查看 `npm run status`。面板已就绪时沿用当前实例。需要启动时在仓库根执行 `npm start`。停止服务前要确认没有任务在跑。

## 自己启动

```bash
npm start
npm run status
npm run doctor
```

启动脚本同步依赖、构建 Pi，并启动 FastAPI、Pi 和 Web 面板。默认网页端口 3000，API 端口 8800。地址以 `config.toml` 和 `npm run status` 为准。使用 `npm run stop` 停止，`npm run restart` 重启。备用端口见[服务与备用端口](serve.md)。

## 配置模型和数据库

通过面板「设置」配置供应商和凭据。在「LCA 计划」中选择全局默认模型，或指定本轮某角色使用的模型。控制面板使用仓库自带 Pi 运行时。模型凭据保存在本机 `.local/credentials/`。请勿写入仓库的明文配置、研究资料和示例。

只在需查询背景数据库时，打开目标库并启用 openLCA Desktop IPC。`config.toml` 的 `[openlca]` 管理地址与端口，默认 `127.0.0.1:8080`。详见[打开 openLCA](../tutorials/basics/openlca.md)。

## 离线检查

```bash
uv sync
npm install
npm run build -w @harness/pi-runtime
uv run --no-sync python src/scripts/doctor.py
uv run --no-sync pytest -q src/tests/test_lca_*.py
npm run typecheck
npm run test:runtime
```

测试使用临时项目和模拟回合。服务联通性、供应商兼容性及真实模型的研究质量应另行验证。了解[外部测试包说明](../../../src/tests/cases/foreground/README.md)中的输入与执行方式后再调用真实模型。
