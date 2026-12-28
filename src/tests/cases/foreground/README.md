# 用私有测试包运行前景清单案例

保留一份基准输入，下一轮只改变需要检验的条件。ZIP 或解压后的目录都放在 Git 仓库外。使用目录时，选择直接包含 `cases.json` 的那一级。脚本只读取所选案例，不解压 ZIP。仓库只提供说明、脚本和临时合成测试。

## 运行一个案例

在已安装依赖的仓库根目录执行。下列命令中的路径和案例编号均为示例。

```bash
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip"
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip" --case demo
```

以上两条命令分别列出可用编号、离线核对文件摘要并打印计划。准备实测时运行 `npm start`，在面板配置默认模型，再执行下列命令之一。

```bash
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground" --case demo --preview
uv run --no-sync python src/scripts/foreground_case.py "/path/to/foreground.zip" --case demo --run --collect
```

- `--preview` 在一个独立项目中上传原件并预览角色、交卷人和模型。它不会发起模型调用。可以跳过这一步。
- `--run` 在另一个新项目中上传、预览并启动任务。运行时使用面板已配置的模型。调用远程模型可能产生费用并向供应商传输资料。控制台显示项目 ID、运行编号和长期日志路径。脚本以退出码 0 表示正式交付，1 表示未交卷。
- 两种模式都只连接本机 API。默认端口 8800，可追加 `--port 端口号`。退出脚本不会停止已发起的后台任务。
- `--collect` 可选，须从运行面板的同一份仓库执行。运行结束后自动生成本机调试包，不会向外发送。省略时保留常规运行行为。

## 复核与回传

每次运行生成独立的 `.local/diagnostics/<项目ID>_<运行编号>.zip`。再次收集同一运行会替换同名包，手工笔记请单独保存。脚本中途退出或之前未加 `--collect` 时，可在任务结束后按控制台提供的编号离线收集。此步骤无需启动面板，也不会再次调用模型。

```bash
uv run --no-sync python src/scripts/foreground_case.py --collect --project PROJECT_ID --run-id RUN_ID
```

| 文件 | 用途 |
|---|---|
| `summary.json` | 运行状态、实际参与的角色与模型、各工具的调用与失败次数。`--run --collect` 还会记录脚本所在工作树的 Git 提交号（可用时）、案例编号和运行选项。事后收集时不推测原命令。 |
| `logs.jsonl` | 筛选后的时间线。按 `seq` 排序，以 `call_id` 配对调用和返回，查看资料编号、页码、局部范围、区域引用、命中位置、分页游标、计算回执 ID 和展示精度、交接消息长度、修改路径、复核和交卷状态。省略页文、图片、会话、提示、修改值和自由文本消息。 |
| `foreground.json`、`manifest.json` | 仅在正式交卷后加入。按运行编号和版本核对归属及成果摘要，复制正式历史中的原文件。暂停或失败时不拿其他版本或当前稿充数。 |
| `observations.md` | 人工复核模板。复制到包外，补充可疑条目 ID、原件位置、交付值与单位、独立复算结果及干预情况。没有交卷时补充脱敏的终止原因和相关事件序号。 |

核对计算时，先用清单行的 `trace.calculation_id` 查 `manifest.json` 中的 `calculations`，再对照筛选日志的工具返回。连续计算应引用上游回执的精确值，展示值可按 `places` 舍入。未采用的试算可在本机 `.local/projects/<项目ID>/records/<运行编号>--0/calculations.json` 中查看。另查跨行 `item_id`、参数行和汇总行的映射口径。

请保留本机完整日志 `.local/projects/<项目ID>/runs/<运行编号>/logs.jsonl`。脚本不会改动它。内部反馈时优先回传检查过的调试包和复核笔记。若需要诊断具体参数，再按事件序号提供脱敏后的局部记录。正式成果、回执和日志元数据仍可能含研究数据、文件名和原文片段。请勿上传原始资料、凭据、角色会话、整个 `.local` 或工作区。

## 组织测试包

包根目录放置 `cases.json`。每个案例有一个独立目录，编号只使用文字、数字、下划线或短横线。`plan.json` 存放前景清单计划字段，`product` 与 `basis` 必填，`scope`、`scenarios` 可选。原件放入 `inputs/`，使用单层文件名。

```json
{
  "demo": {
    "plan.json": "<计划文件摘要>",
    "inputs/source.csv": "<资料文件摘要>"
  }
}
```

尖括号部分替换为文件原始字节的 SHA-256 小写十六进制摘要。脚本按“原始资料，作为研究证据”上传指定的输入。复核说明、评分和答案应留在输入目录及清单之外。以上结构只用于外部案例脚本，面板仍可接收任意份数的混合材料。
