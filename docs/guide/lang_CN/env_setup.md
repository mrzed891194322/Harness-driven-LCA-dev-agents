# 开发与运行环境

本轮在 Linux 验证。macOS 和原生 Windows 尚未回归。Windows 请另装 Git for Windows。请安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)、Node.js 22+ 和 npm。Python 版本由 `.python-version` 指定。仓库根目录保留 `config.toml`。

```bash
uv --version
node --version
npm start
npm run status
```

启动脚本同步依赖、构建 Pi，启动 FastAPI、Pi 和 Web 面板。默认网页端口 3000，API 端口 8800。使用 `npm run stop` 停止，`npm run restart` 重启。备用服务参见 [独立开发环境](../../ops/SERVE_DEV.md)。

## 配置模型和数据库

通过面板「设置」配置供应商和凭据。在「LCA 计划」中选择全局默认模型，或指定本轮某角色使用的模型。控制面板使用仓库自带 Pi 运行时。模型凭据保存在本机 `.local/credentials/`。请勿写入仓库的明文配置、研究资料和示例。

只在需查询背景数据库时，打开目标库并启用 openLCA Desktop IPC。`config.toml` 的 `[openlca]` 管理地址与端口，默认 `127.0.0.1:8080`。详见[面板说明](../tutorial/basics/openlca.md)。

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
