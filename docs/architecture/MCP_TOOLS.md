# 角色如何获得操作

## 控制服务

`src/backend/lca/control.py` 按角色生成 `harness_control` 的操作和参数约束。项目 ID、节点、身份、主文件和最近读取的修订由服务绑定。模型不能通过工具参数改写这些权限。

| 操作 | 用途 |
|---|---|
| `read()` | 读取主文件。用 `source` 读取本轮非 PDF 资料，用 `input` 读取已绑定的只读输入。 |
| `inspect_schema()`、`validate()` | 查看类型或主动预检。预检没有正式接收效力。 |
| `edit(changes)` | 授权写者执行 JSON Patch 的 add、replace、remove。空路径允许替换整份 JSON 对象。 |
| `review(verdict, note, item_ids?)` | 仅授权复核者可以登记意见，绑定最近读取的主稿修订。 |
| `send(to, message)` | 联系许可范围内的同事。成功后结束本回合。 |
| `pause(reason)` | 描述缺项并等待补料。再次启动时沿用已回存的稿件。 |
| `deliver()` | 仅本节点交卷人可以发起。拒收后当前角色可以自行修正、联系他人或请求补充。 |

## 读取大清单

小稿件以 `data` 返回。大稿件改为 JSON 字符串分页。用 `read(index=true)` 查行 ID，再用 `read(item_ids=["I1"])` 取条目。已绑定输入可在相同调用中加 `input="inventory"`。清单索引和指定行也可能需要续读。

保留读取参数，按返回的 `next_offset` 续读并拼接 `text`，直到 `has_more=false`。偏移量按 Unicode 字符计算，序列化后每次回复最多 16 KiB。主稿续读时传回首段的 `revision`，稿件变化后从头重读。无需访问临时路径。

## 业务服务

[file_reader](../../harness/tools/file_reader/README.md) 只有在角色的 `tools` 明确列出操作时才启用。用本轮短编号或完整 ID 请求 PDF。授权由宿主传入，文件路径不进入工具参数。调用 `pdf_render` 时可以用 `region=[左,上,右,下]` 放大子图，坐标相对可见整页从 0 到 1。按返回的 `region_ref` 引用原页位置，仍需核查表格重复和图内数字。

`pi.business_bindings` 只接入按名称获准的只读操作。内置映射的检索角色可以检查 openLCA 连接、查询候选及供应关系、批量核对已知过程与流的组合，并通过 `inspect_provider` 获取定量参考与边界证据。前景清单默认不需要数据库。

仅授权该操作的进程收到 `HARNESS_PROVIDER_DIR`。成功配对后，工具创建不可覆盖的本轮回执。映射节点的同事可用 `read(provider_receipt_id=...)` 读取该证据，支持按偏移量续读，不授予数据库访问权或文件路径。换轮、续跑后重新查证。授权库原文留在本机，参见[背景映射交付](ARTIFACTS.md#背景映射交付)。

工具包可用 MCP 封装已安装的 CLI 并提供方法说明。注册了服务并不代表每个角色都能使用它。准确配置 `server.operation` 并核查实际实现。见[个人 MCP 示例](../../.agents/skills/harness-edit/references/tools.md)。

## 计算服务

[calculation](../../harness/tools/calculation/README.md) 对资料和工作稿只读。默认供前景清单三个岗位、映射编辑者与复核员使用。两项操作可以独立授权。

- `evaluate` 只要求 `expression` 和结果 `unit`。纯数字直接列式。具名变量可用 `values` 字典简写，输入单位默认 `"1"`。需要单位、来源或前次结果时改用 `inputs` 数组，不能同时传两者。
- `convert` 要求 `quantity`、`from_unit`、`to_unit`，仅换算同量纲单位。可附 `ref`、`observation` 或 `item_id`。

成功调用返回 `calculation_id`，`exact` 保存精确分数或整数。`places` 仅舍入返回的 `quantity`。例如计算 `20 / 3` 时指定 `places=1`，得到 6.7。下一步 `evaluate` 的 `inputs` 用 `name` 和上一步的 `calculation_id` 引用 20/3，再乘 3 得 20。若引用清单行，再附 `item_id`。

宿主只向计算服务注入本轮回执目录 `LCA_CALC_DIR`。工具将成功结果保存为 `<calculation_id>.json`。调用仅表示试算，清单通过显式 ID 采用结果。详见[计算回执与归档](ARTIFACTS.md#计算回执)。
