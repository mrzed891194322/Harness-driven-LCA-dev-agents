# 只读资料工具 file_reader

这是独立的本地 stdio MCP 服务，首版读取 PDF。运行 `uv sync --locked` 安装文字提取与页面渲染依赖。按岗位在 `node.yaml` 中授权所需操作，例如

```yaml
tools: [file_reader.pdf_search, file_reader.pdf_read, file_reader.pdf_render]
```

宿主用 `LCA_READER_MANIFEST` 传入当前回合授权清单的路径。清单包含工作区根路径及所选原件的编号、短编号、文件名和 SHA-256。Agent 只传本轮短编号或完整资料 ID。服务从 `sources/<id>/raw` 读取选定副本，核对实际路径和摘要，拒绝路径参数、链接和被替换的副本。短编号仅在本轮有效，写入成果时按返回的 `ref` 引用正式 ID 和 PDF 物理页码。

## 查到并核对证据

1. `pdf_search(source="S1", query="energy")` 在文字层按字面检索，不区分大小写。每次最多检索 24 页，返回最多 10 处命中的页码、页内字符位置和片段。用每条命中的 `ref` 定位。
2. `pdf_read(source="S1", page=3)` 读第 3 页及图像提示。页码从 1 开始。表格可另试 `layout=true` 尽量保留列距。提取的行可能重叠、错位或重复，核实列名、单位与合计后再采用。
3. 这两项操作返回非空 `next_page` 时，用它作为下一次的 `page`，同时用 `next_offset` 作为从 0 开始的 `offset`，为空时传 0。保持检索词或排版选项不变。长页会在同一页续读，序列化的文字结果每次最多 16 KiB。
4. 支持图片的模型可以用 `pdf_render(source="S1", page=3)` 核查插图、扫描页及表格。页面作为 MCP 图片附件返回，长边不超过 1800 像素，JPEG 最大 3 MiB，内存中生成。日志中的文字仅提供页码标识及尺寸。

本版本不执行 OCR。未命中关键词、未提取到文字或模型无法查看图片时，请记录资料编号与页码，注明无法查证的范围，需要时请用户提供可读副本或人工核对。单份 PDF 读取预算为 64 MiB，超出时可分拆；加密文件请提供已解锁副本。使用外部模型时，返回的文字或原页图像可能发送给模型提供方。分享日志前检查原文片段。

## 离线测试

在仓库根目录执行 `uv run --no-sync pytest -q src/tests/test_file_reader.py`。用合成 PDF 检查读取权限、检索、分页及通过真实 stdio MCP 返回图像的行为。
