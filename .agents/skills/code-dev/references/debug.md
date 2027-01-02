# 按运行编号排查

在「运行详情」记下项目和运行编号。最新一次任务也可从 `.local/projects/<pid>/runs/current.json` 确认。旧任务直接定位对应编号。面板只预览最近 300 条事件。服务进程的 `.local/logs/` 用于查启停与通信。

## 先读长期记录

打开 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`，逐行读取 JSON。结合同目录的 `plan.json` 核对计划、节点和角色，结合 `state.json` 核对任务状态。消息、工具参数与结果可能包含原始研究数据，即使经过常见凭据遮蔽也应在分享前审查。

| 要回答的问题 | 优先核对 |
|---|---|
| 哪一次、什么时候、谁在做 | `project_id`、`run_id`、`seq`、`time`、`workflow`、`node`、`agent` |
| 使用了什么工具，结果如何 | 按 `call_id` 关联调用和返回，核对 `tool`、`args`、`result`、`ok` |
| 哪次计算被采用 | 用前景行 `trace[].calculation_id` 核对 `manifest.json` 顶层 `calculations` 及上游回执。全量回执见 `records/<run_id>--0/calculations.json`，本轮实际调用看日志 |
| 谁转交给谁、是否被拒收 | 按 `type` 区分操作，查看 `agent`、`to`、消息和拒收原因 |
| 哪个版本被接收 | 对照可用的 `version`、`digest` 以及 `records/<节点执行标识>/receipt.json` |

`run_start` 给出本轮计划和输入摘要。`tool_call` 和 `tool_result` 用宿主生成的调用 ID 关联。`model_start`、`model_end` 可用于核查实际模型和可用的用量字段。不同事件的字段有差异。只看到调用未看到返回时记录为待核实。消息已转交、模型停答和预检通过都不足以说明正式交付。正式交付可核对 `delivery`、`artifact` 和 `run_end` 事件，以正式版本和接收记录为准。意外退出时末尾事件可能缺失。

## 先看概况，再核对细节

将下面的两个占位符换成待查编号。代码逐行统计事件类型，无需在终端打印输入、提示或返回值。

```python
from collections import Counter
from pathlib import Path
import json

path = Path(".local/projects/<pid>/runs/<run_id>/logs.jsonl")
with path.open(encoding="utf-8") as log:
    counts = Counter(json.loads(line)["type"] for line in log if line.strip())
print(counts)
```

核对调用与结果时以 `call_id` 为准。一次 GUI 预览事件和一条详细调用记录可能对应同一动作，不能把它们重复计入调用次数。对论文实验，请另记测试包版本和代码提交，保留原日志，对外只分享人工核查过的必要内容。

## 调用权限与重跑

缺少工具时核对 `control.descriptors`、`pi.business_bindings`、计划中对应的角色和获准资料。不要放开仓库读取或任意 Shell 来排查。工作稿只经控制操作修改。

「继续本次运行」会重建工作区、装载已回存的稿件并分配新运行编号。核对 `run_start.restart_of` 后，分别保留前后两次的日志。非正常退出时先确认最后一次成功回存，避免把新启动当成自动断点恢复。

[工作区与归档](../../../../docs/zh-CN/architecture/ARTIFACTS.md) · [离线验证](constraints.md)

## 调试包和长内容

使用 `src/scripts/foreground_case.py --collect --project <pid> --run-id <run_id>` 导出指定轮次。不要将本地诊断包或真实原文加入 Git。调试包内日志经过筛选，缺原文时按序号在本机对照完整日志。

排查资料调用时核对本轮别名、原始 ID 与 PDF 页码。检查 `next_offset`、`next_page`、图像提示、长稿分段和工作稿修订。读取失败与原件缺数据要分开记录。遇到旧版 Pi 行为先确认已重新构建并重启服务。
