# 从外部 ZIP 运行前景清单案例

将测试包放在 Git 仓库以外，在仓库根执行命令。脚本直接读取 ZIP，不会将原件解压进仓库。本目录仅保留说明。自动回归使用临时合成文件。

## 检查和运行

先在仓库根安装依赖。以下两条命令只读本机测试包，分别列出案例和核对选定案例的文件摘要与研究计划。请替换文件路径和编号。

```bash
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip"
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip" --case demo
```

运行 `npm start` 后，在面板配置模型并设置默认模型。核对计划和输入范围，再按需采用以下任一方式。

```bash
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip" --case demo --preview
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip" --case demo --run
```

- `--preview` 只把选中的原件和计划发往本机面板，返回节点、交卷人和岗位模型。
- `--run` 在独立项目中上传、预览并启动任务，模型可接收选定的研究资料，使用远端服务可能产生费用。脚本不读取模型凭据。控制台显示项目、运行编号和日志路径，退出脚本不停止后端任务。
- 使用自定义端口时，增加 `--port 端口号` 指向 API，默认端口为 8800。只连接本机。

复核时对照结果页正式版本和 `.local/projects/<项目>/runs/<运行编号>/logs.jsonl`。即使未交卷也请保留对应日志。分享前核对内容，避免泄露研究资料和敏感信息。

## 组织测试包

包根目录放置 `cases.json`。每个案例使用一个独立目录，编号由文字、数字、下划线或短横线组成。目录内的 `plan.json` 存放前景清单的四个计划字段，`product` 与 `basis` 必填，`scope` 与 `scenarios` 可选。原件放入 `inputs/`，使用单层文件名。脚本会按“原始资料，作为研究证据”上传。

以下是清单示意，尖括号部分须替换为文件原始字节的 SHA-256 小写十六进制摘要。

```json
{
  "demo": {
    "plan.json": "<计划摘要>",
    "inputs/source.csv": "<资料摘要>"
  }
}
```

只给可信的测试包运行权限。脚本仅上传当前编号清单中列明的资料。核验说明、评分和答案应留在输入目录和清单之外。以上结构只针对外部案例脚本，面板仍可接收任意格式和份数的原始材料。
